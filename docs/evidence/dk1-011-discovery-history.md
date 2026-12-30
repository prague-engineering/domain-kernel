---
schema_version: 1
id: dk1-011-discovery-history-41466138
type: verification
created_at: "2026-12-30T08:28:27Z"
producer:
  skill: application-verification
subject:
  work_id: DK1-011
  base_revision: 8428a58f2ea85988798d412645ae9f08fd40432f
  change_reference: "sha256:41466138d3144e4a436843f24a427d79239b392f156f02bfd1defe6e0c152624"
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
digest at the reviewed product commit. If a separate CI exception follows,
use the product commit linked in the pull request in place of `HEAD`.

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

In the previous installed comparison on Python 3.13.12 and 3.14.3,
the receiver counted 62 handoffs per interpreter
under 20 invocations and 56 logical requests. All 62 transport comparisons
matched. There were 40 successful and 22 invalid outcomes on each version.
The managed draft had 7,957 bytes and the LiteLLM draft had 8,012 bytes
in the unchanged control. The added schema field raised those observations
to 7,997 and 8,052 bytes. For both profiles the retry of the changed draft
preserved the body. These are measurements of the fixture with its temporary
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

## Separate measurement from settlement

At [the preceding checkpoint](https://github.com/prague-engineering/domain-kernel/commit/723d8d1386a5079b5e6c01c35c3706161ce3e907)
a worker could save an HTTP reply and clear uncertainty before the vendor
checked its finish reason. Cancelling or terminating the worker at that
point left a pending dispatch marked as observed. A shortened request
header also hid the latest reservation ID from an outstanding step.

- The [vendor barrier][vendor-pause] exposed one pending send on both
  databases. Cancellation and ordinary rejection kept its measured bytes,
  elapsed time and reported zero input tokens. Both fresh clients saw the
  same possible send with the corresponding cancelled or invalid outcome.
- [Worker termination][interruptions] between measurement and settlement
  preserved the pending ID and uncertainty. Termination just after
  settlement left an observed response without a stage verdict. Two new
  processes read the same facts with retention enabled and disabled.
- A [failed commit or mismatched marker][settlement] left both the marker
  and uncertainty in place. Losing the acknowledgment after commit left
  both cleared. Each case had one call and preserved the measured response.
- With a [short header][marker] or [missing request][gaps], both stores
  preserved every indexed reservation ID, including the latest. Missing
  details stayed absent and dispatch stayed unknown. The interrupted run
  refused recovery without a new call.

## Reopen incomplete history and verify provider replies

The broader SDK runs on the [previous checkpoint](https://github.com/prague-engineering/domain-kernel/commit/dbd716f3b9a66d0fdf4fb1104b0fc3433e6fddd3)
exposed a registration regression. A completed claim pointing to a missing
run raised a stale-selection error. Both the original and a new client now
receive the [workspace incompatibility error][discovery-retry]. The original
six damage variants cover the previously interrupted workspace selection.

Two earlier deadline failures are also part of the record. The original
SQLite writer was fenced successfully. The successor exceeded its ten-second
wait under load. A separate [focused pass][focused] exhausted a 50 ms
budget without a provider entry. The deadline covers preparation as well
as the call. Each original case passed once in isolation with its deadline
unchanged. Separate pre-entry and post-entry expiry controls preserve the
baseline and distinguish zero from one entry. No timing guarantee follows.

- On SQLite and PostgreSQL, [missing headers][gaps] left an outstanding
  request in its original position after two fresh reads. This held after
  successful cleanup and with a pending marker. No additional call occurred.
- Both [managed routes][rejected] refused synthetic authentication metadata
  in full or truncated responses. No draft or replayable reply resulted.
  A rejected LiteLLM stop reason left delivery possible with a measured
  envelope and zero reported input tokens.
- [Nested journals][nested-capture] reported an available reply in either
  order. Public replay succeeded before removal. Removal changed only the
  reply state and exact replay stayed unavailable.
- The [continuation controls][continuation-key] refused reuse with a
  missing child key, also through a new alias and the automatic key.
  The store stayed absent. Restoring it recovered the saved child.
  A separate installed control repeated the selector, alias, automatic
  and changed-parent cases with both a shared and distinct child key
  version. All 20 refusals across both databases left the key absent,
  the saved views unchanged and the provider counter steady.

A fresh Python 3.14 installation repeated the two-profile comparison.
All 62 observed bodies matched their attempt commitments across 56
logical requests and 20 invocations. The stage validator accepted 40
outputs and rejected 22. Only synthetic fixtures were retained privately.

The commands below describe the reproducible full selection. The new
verification targeted the changed execution and recovery paths. The
earlier format refusals, untouched portable bundle, browser scenarios
and bounded model use the same inputs and contracts. Their evidence
remains applicable. The pull request records revision-specific results
and separate independent assessments.

## Regression checks

- The [pending marker][marker] contradicted both an empty reservation
  history and a history ending one attempt early. Each storage engine
  returned unknown after the omission. The earlier attempts remained
  available and inspection made no calls. A real stop before reservation
  remained distinguishable.
- A [deferred question pass][questions] and a [mapping refusal][mapping]
  each produced one outstanding request. Replacing the draft preserved
  the prior observed failure as completed. Another failure remained
  outstanding on the new draft. An [unobserved reply][reopened-review]
  stayed uncertain even when the new review succeeded. An [expired mapping
  batch][mapping-batch] left the earlier validated request complete and
  showed that the next batch had no reservation.
- A [changed or omitted parent][key] under an existing key and
  [inaccessible or stale parents][scope] failed without creating private
  key material. New authorized work could initialize its own key.
- With request capture enabled, [rolling back the marker][reservation]
  left zero private request rows. A later explicit resume succeeded.
  Losing confirmation after commitment left one possible attempt and
  its authorized request. Neither failure reached the receiver.
- [Renewing the same worker's grants][renewal] while the first draft was
  in flight preserved the ordinary retry. The generation on each attempt
  matched the independently framed lease pair held at reservation. A
  separate [recovery][replay] preserved the original attempt and recorded
  a resumption after an invalid replay.
- When the host [declined the first attempt][declined], two nested
  journals released their unused entries. A rollback of the next
  reservation left no entries. An explicit resume succeeded. Loss of
  confirmation after commitment preserved the possible attempt, with
  zero calls to the underlying provider on resume.
- Both [HTTP adapters][provider] preserved missing provider IDs, absent
  usage, a single reported token count and a mixed pair of replies through
  draft provenance and local replay. A missing first report followed by
  zero input and nine output tokens left both draft totals unknown.

## Receipt inputs for DK1-012

Read a single `DiscoveryHistory.version` and merge both step sequences by
`order` and `id`. Correlate the run, invocation ID and issuance with each
logical request, stage, pass, provider and policy. Use the ordered
`reservation_ids` and the matching attempts. Each attempt supplies the
ordinal, predecessor, lease generation, trigger, UTC start, observed end,
monotonic duration, outcome, uncertainty, byte ceiling, measured lengths,
provider report and current replay availability. A missing header or
unmatched dispatch leaves a gap. Use `step.attempt_ids`
for surviving links. Check `complete_history` before counting detailed
outcomes. A journal read refers to a prior attempt. A custom reader can have
opaque internal effects and one separate parent report.

The [fenced writer][writer] records a possible dispatch before handoff.
Measurement alone leaves it possible. Only the matching guarded settlement
clears uncertainty. Validation of the stage result follows separately.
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
    tests/integration/discovery/test_schema_discovery.py::test_expired_mapping_batch_does_not_reopen_the_completed_request \
    tests/integration/discovery/test_schema_discovery.py::test_only_the_latest_unfinished_review_is_outstanding \
    tests/integration/discovery/test_schema_discovery.py::test_v23_restarts_partial_review_without_losing_its_run \
    tests/integration/discovery/test_schema_discovery.py::test_v23_maps_after_local_review_and_preserves_draft_if_deferred \
    tests/integration/discovery/test_schema_discovery.py::test_question_led_review_reopens_only_a_grounded_missing_link \
    tests/integration/sdk/test_maintenance.py::test_restored_receipts_need_no_private_key_or_reader \
    tests/integration/sdk/test_workspace_record_identity.py::test_discovery_retry_cannot_return_a_different_run \
    tests/integration/discovery/test_focused_omissions.py \
    tests/integration/sdk/test_database_compatibility.py \
    tests/integration/shared/infrastructure/test_postgresql.py \
    tests/unit/shared/infrastructure/test_workspace_format.py \
    tests/integration/sources/test_docling_sources.py::test_discovery_resumes_deferred_capture_and_keeps_full_pages
```

The core checks passed for the wheel and source archive on Python 3.13.12
and 3.14.3. The 74 changed SDK source files matched both distributions
byte for byte. All 1,137 package files matched the wheel on each interpreter.
The focused wheel checks passed 261 cases on 3.13 and
118 on 3.14. Both included the six registered-result variants, both
SQL engines and the new interruption, settlement and missing-ID controls.
The preceding checkpoint passed 243 and 72 cases respectively before the
interruption and partial-loss probes exposed the gaps above. The earlier,
broader installation below used the prior checkpoint.

At that checkpoint, each installation matched all 1,135 package files
in its wheel. The 309-case selection passed 301 cases per interpreter.
Eight PostgreSQL checks skipped their SQLite parameters. Matching each
case by name confirmed that all eight ran and passed on PostgreSQL.

The first 309-case run on Python 3.13 had 300 passes, the same eight
exclusions and one [draft recovery failure][restart-draft]. File access
on the host stalled during that run. The recovered checkpoint contained
a successful draft and a refusal while opening the review dispatch
journal. Both stores passed integrity checks. Neither retained a pending
dispatch marker. The reported failure omits the underlying operating
system error. A controlled access-check timeout, an interrupted check
and a busy journal each reproduced the same refusal with no review call.
The normal control made both calls. All seven recovery cases passed
as a group and the full selection passed in a fresh process on
the same installation. Both follow-ups used the original deadlines.

An earlier 301-case build had 291 passes on Python 3.13 and 290 on 3.14.
Eight PostgreSQL-only cases skipped their SQLite parameters on each run.
Both timed out waiting for the resumed SQLite writer after the original
writer had already been rejected. The grouped shape preview rejected
the valid SHACL edit on both versions. The single edit also failed on 3.14.
For each version the following command reruns both lease cases and both
shape cases in isolation with the original limits.

```sh
"$py" -I -m pytest -q --tb=short --durations=9 \
    tests/integration/discovery/test_discovery_lease_takeover.py::test_discovery_takeover_fences_original_checkpoint_at_same_version \
    tests/integration/discovery/test_connected_pipeline.py::test_review_edited_shape_outside_transaction
```

All four passed on both versions. A separate timing probe observed
SQLite resuming in 3.91 and 4.69 seconds against a ten-second wait.
Valid shape parses took at most 1.64 seconds of the 2.5-second budget.
The failing runs had no individual parse timings, so the exact cause
of the preview failures remains unconfirmed. The all-files check also
caught a module-level function in the discovery application. Moving it
to `DispatchEvidence` preserved its logic and satisfied the layout rule.
A later [retry control][declined] found a leftover private entry after a
proven decline and a rolled-back second reservation. The rebuilt wheel
passed the corrected cleanup and the lost-confirmation control on both
databases with the original waiting periods.

A subsequent Python 3.13 receiver comparison found one ordinary retry
labeled as a resumption during a heartbeat. Renewing a grant between
assembly and the reservation transaction also left the earlier
generation on that attempt. The [controlled renewal test][renewal]
reproduced both errors on both stores. The corrected writer binds the
generation under both locks. The reader distinguishes a recovered
attempt from a new retry within the same execution.

Ruff, BasedPyright and the all-files pre-commit check passed. The earlier
installed build exposed a change to an already completed step on admission.
The [interrupted reader][stage-stop] and [two-batch mapping][mapping-batch]
checks passed after correcting the projection. During development
the original deferred-document control exposed a processing mismatch.
The [new controls][deferred] also failed before the correction and
passed afterwards on both databases. The [existing page check][pages]
passed with the same completed revision.

On an earlier revision the full Python 3.13 coverage run had five timing
failures. The five cases passed separately without a change to their time
limits. The optional asset cases also passed with their fixtures installed.
The pull request records checks for the exact revision submitted for review.

All six notebook checks passed, including a restart with zero new calls.
All eight uncached documentation tasks, six site browser tests and four
JupyterLab and Notebook scenarios passed. The local browser runs used
the same tests with the pinned full Chromium on private ports. The
headless shell did not schedule the callbacks needed to load the site.
An earlier notebook restart and individual tours exceeded their limits
during simultaneous suites. They passed in separate runs with the
original deadlines, including the 90-second Notebook wait. All four
scenarios then passed together on the corrected SDK with numerical
thread counts limited to one.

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
| AC-06 | 05–06 | PASSED | Zero calls followed both marker failures. Killing a worker after entry preserved one possible call without a fabricated finish, charge or usage. The settlement transaction survived rollback and lost confirmation. | [settlement][settlement], [vendor pause][vendor-pause], [reservation][reservation], [interruptions][interruptions], [outcomes][outcomes], [limits][limits] |
| AC-07 | 06–07 | PASSED | The first receiver report contained zero input tokens, nine output tokens, two reasoning tokens and a cache miss. Missing fields on the next reply remained unknown. | [outcomes][outcomes], [measure][measure] |
| AC-08 | 08 | PASSED | Each capture category required separate authority. Removing either body revoked exact replay. History and the other body remained available under their own permissions. | [removal][removal], [authority][authority], [handling][handling] |
| AC-09 | 09 | PASSED | The SDK recorded the descriptor and safety declaration before control passed to the reader. A matching report stayed on its parent. Foreign and altered reports failed. | [declaration][declaration], [reports][reports], [scenario][scenario] |
| AC-10 | 05–10 | PASSED | Separate processes agreed before termination and on two later opens. Indexed IDs survived both complete and partial header loss. | [marker][marker], [gaps][gaps], [process][process], [interruptions][interruptions], [missing][missing], [draft restart][restart-draft] |
| AC-11 | 01–10 | PASSED | The owning storage, checkpoint, lease, journal and discovery checks exercised both databases and the installed SDK. The private key stayed outside the relational backup. Portable wire version 2.0 was unchanged. | [restore][restore], [sqlite][sqlite], [postgres][postgres], [writer][writer] |

## Requirement coverage

Open a group for the observation and evidence behind each numbered
requirement. The table combines the focused checks above with unchanged
controls from the previous checkpoint. AC-11 covers every group.

<details>
<summary>REQ-01 · Describe the intended work · AC-01, AC-02</summary>

| Requirement | GE-117 | Observation | Evidence |
|---|---|---|---|
| REQ-01.1 | PASSED | The independently encoded project, model and approved revision matched the stored intent. | [scope][scope], [processing][processing] |
| REQ-01.1.1 | PASSED | Reusing the key in another project created a different run and commitment. | [scope][scope] |
| REQ-01.1.2 | PASSED | The independent frame included the selected model ID and reproduced the stored commitment. | [processing][processing], [oracle][oracle] |
| REQ-01.1.3 | PASSED | Approving a changed definition invalidated the earlier binding. | [approvals][approvals] |
| REQ-01.2 | PASSED | The independent calculation matched for two PDFs and equivalent option forms. | [processing][processing] |
| REQ-01.2.1 | PASSED | Reversing the source order or omitting the second revision caused a conflict. | [processing][processing] |
| REQ-01.2.2 | PASSED | Different page selections on one revision conflicted. Completing deferred pages preserved the original intent. | [processing][processing], [deferred][deferred], [pages][pages] |
| REQ-01.2.3 | PASSED | Switching the two questions or editing one question caused a conflict. | [processing][processing] |
| REQ-01.2.4 | PASSED | Replacing the final period with an exclamation mark caused a conflict. | [processing][processing] |
| REQ-01.2.5 | PASSED | The independently framed compact strategy matched the stored selection. | [processing][processing], [oracle][oracle] |
| REQ-01.2.6 | PASSED | Explicit default options recovered the original job. A changed effective date conflicted. | [processing][processing] |
| REQ-01.2.7 | PASSED | The original policy commitment matched. A profile change stopped both restart and key reuse. | [profiles][profiles], [processing][processing] |
| REQ-01.3 | PASSED | Absent, empty and numeric zero had distinct encodings. | [frame][frame], [vectors][vectors] |
| REQ-01.4 | PASSED | The encoder counted two UTF-8 bytes for `č` and preserved trailing whitespace. | [frame][frame], [vectors][vectors] |
| REQ-01.5 | PASSED | Reversing insertion order left the map encoding unchanged. | [frame][frame] |

</details>

<details>
<summary>REQ-02 · Recognize the same job · AC-02</summary>

| Requirement | GE-117 | Observation | Evidence |
|---|---|---|---|
| REQ-02.1 | PASSED | The caller recovered the same run after a lost acknowledgment. | [competing][competing] |
| REQ-02.2 | PASSED | Each altered input caused a conflict before a new provider call. | [processing][processing] |
| REQ-02.3 | PASSED | The new jobs recorded distinct link kinds for continuing and starting over. | [experiments][experiments] |
| REQ-02.3.1 | PASSED | The continuation kept the parent ID and prompt and read only deferred material. | [experiments][experiments] |
| REQ-02.3.2 | PASSED | The fresh experiment named the selected parent after reopening. | [experiments][experiments], [key][key] |
| REQ-02.4 | PASSED | Distinct keys over the same files created distinct runs. | [key][key] |
| REQ-02.5 | PASSED | History and provider counts stayed unchanged after conflicting submissions. | [processing][processing], [profiles][profiles] |
| REQ-02.6 | PASSED | Two simultaneous clients observed one run with one reader invocation. | [competing][competing] |
| REQ-02.7 | PASSED | The keyword-only `experiment_from` accepted a previously inspected result on a fresh start. | [model][model], [key][key] |
| REQ-02.8 | PASSED | Foreign, stale or unreadable parents produced no new run, key, audit event or send. | [scope][scope], [key][key] |
| REQ-02.9 | PASSED | Omitting the original link or substituting a second parent under the same key failed. | [key][key] |
| REQ-02.10 | PASSED | The unlinked control had neither a parent ID nor an experiment link. | [experiments][experiments] |
| REQ-02.11 | PASSED | The experiment and the fresh control read both spans and omitted the old proposal. | [experiments][experiments] |

</details>

<details>
<summary>REQ-03 · Identify effective requests · AC-03, AC-04, AC-05</summary>

| Requirement | GE-117 | Observation | Evidence |
|---|---|---|---|
| REQ-03.1 | PASSED | Fresh readers had distinct IDs. Each accepted request belonged to its own reader. | [outstanding][outstanding], [reports][reports] |
| REQ-03.2 | PASSED | The independent input frame reproduced the logical request before and after mapping. | [handoff][handoff], [oracle][oracle] |
| REQ-03.2.1 | PASSED | Both logical requests carried the exact ID recorded at custom reader entry. | [reports][reports] |
| REQ-03.2.2 | PASSED | The draft and review stage names matched the independent gateway log. | [repair][repair] |
| REQ-03.2.3 | PASSED | Whole-graph and targeted work used the same stage and distinct pass identities. | [repair][repair], [reuse][reuse] |
| REQ-03.2.4 | PASSED | The first stage instructions differed from the run prompt. Editing them changed the logical ID. | [handoff][handoff] |
| REQ-03.2.5 | PASSED | Adding a trailing space to the schema changed its identity even when the mapped bytes matched. | [handoff][handoff] |
| REQ-03.2.6 | PASSED | Reordering context changed the commitment. A changed request could not claim the original ID. | [handoff][handoff], [reuse][reuse] |
| REQ-03.2.7 | PASSED | Reversing evidence changed the request. The independent encoder matched the ordered input. | [handoff][handoff], [oracle][oracle] |
| REQ-03.2.8 | PASSED | Changing the output token setting produced a distinct logical request. | [handoff][handoff], [reuse][reuse] |
| REQ-03.2.9 | PASSED | A different provider profile produced a distinct commitment with the same input. | [reuse][reuse], [oracle][oracle] |
| REQ-03.2.10 | PASSED | Changing only the execution policy conflicted with the original ID. | [reuse][reuse], [processing][processing] |
| REQ-03.3 | PASSED | The unchanged draft retry had one logical ID under the original invocation. | [handoff][handoff] |
| REQ-03.4 | PASSED | A foreign invocation or witness failed validation and received no attribution. | [reports][reports] |
| REQ-03.5 | PASSED | Recovery retained the issuance and reader ID across a change in writer generation. | [replay][replay], [takeover][takeover] |
| REQ-03.6 | PASSED | An invalid local reference failed admission. No local witness token appeared in the history. | [reports][reports], [scenario][scenario] |
| REQ-03.7 | PASSED | Whole-graph review kept the draft's reader and issuance. | [repair][repair] |
| REQ-03.8 | PASSED | The targeted repair kept that issuance and used its own request and repair trigger. | [repair][repair] |
| REQ-03.9 | PASSED | Each changed input failed both attempts to reuse the original identity. Its stored header remained intact. | [reuse][reuse] |
| REQ-03.10 | PASSED | An independent encoder reproduced the DKEX1 framing and keyed request commitments. | [frame][frame], [oracle][oracle] |
| REQ-03.11 | PASSED | Reversed sequences and shifted field boundaries remained distinguishable. | [frame][frame], [reuse][reuse] |
| REQ-03.12 | PASSED | An unchanged retry advanced to ordinal two with byte-identical input and no visible retry field. | [handoff][handoff], [ordinal][ordinal] |
| REQ-03.13 | PASSED | Adding an ordinal to visible context, changing a schema field or editing mapped instructions changed logical identity. | [handoff][handoff] |

</details>

<details>
<summary>REQ-04 · Observe the final handoff · AC-03, AC-04</summary>

| Requirement | GE-117 | Observation | Evidence |
|---|---|---|---|
| REQ-04.1 | PASSED | Each receiver body matched the committed final handoff on both HTTP adapters. | [handoff][handoff], [fence][fence] |
| REQ-04.2 | PASSED | Adding one space to the HTTP envelope changed only the transport commitment. | [handoff][handoff] |
| REQ-04.3 | PASSED | A host-managed gateway supplied no transport bytes and the transport field stayed unknown. | [history][history] |
| REQ-04.4 | PASSED | The independently decoded messages matched the assembled instruction commitment. | [handoff][handoff], [oracle][oracle] |
| REQ-04.5 | PASSED | The independent calculation matched the response format in the actual body. | [handoff][handoff], [oracle][oracle] |
| REQ-04.6 | PASSED | The provider transformation field stayed unknown for every recorded HTTP handoff. | [handoff][handoff] |
| REQ-04.7 | PASSED | Each handoff used a distinct client request ID. The unchanged retry retained the same model input. | [handoff][handoff] |
| REQ-04.8 | PASSED | The original ordinal-bearing journal row remained byte-identical and readable with its original input. | [historical][historical] |
| REQ-04.9 | PASSED | An old entry could not satisfy the new input. The coordinated call created a separate protected entry. | [historical][historical] |

</details>

<details>
<summary>REQ-05 · Count attempts · AC-05, AC-06, AC-10</summary>

| Requirement | GE-117 | Observation | Evidence |
|---|---|---|---|
| REQ-05.1 | PASSED | Each profile's receiver events mapped to distinct durable attempt IDs, including repeated logical inputs. | [marker][marker], [handoff][handoff] |
| REQ-05.2 | PASSED | The attempt visible at gateway entry kept its ID through completion and reopening. | [history][history] |
| REQ-05.2.1 | PASSED | Each retry named the same run as its invocation and request. | [history][history] |
| REQ-05.2.2 | PASSED | An uninterrupted retry stayed a retry after renewal. The fixtures distinguished initial work, whole-graph review and targeted repair. | [renewal][renewal], [repair][repair], [history][history] |
| REQ-05.2.3 | PASSED | An unchanged retry advanced to two. The first call under changed input started at one. | [handoff][handoff] |
| REQ-05.2.4 | PASSED | Each retry linked to the preceding attempt. First attempts had no predecessor. | [handoff][handoff] |
| REQ-05.2.5 | PASSED | The recorded generation matched both grants at the writer locks, including a renewal after preparation. Recovery preserved the earlier generation. | [renewal][renewal], [replay][replay] |
| REQ-05.2.6 | PASSED | Each request identified its selected profile. The attempt retained the protected configuration reference. | [oracle][oracle], [handoff][handoff] |
| REQ-05.3 | PASSED | Every request under the accepted reader carried the same sealed issuance as its parent. | [repair][repair], [reports][reports] |
| REQ-05.4 | PASSED | Recovering a saved reply left the original send and receiver count intact. | [replay][replay] |
| REQ-05.5 | PASSED | Both requests retained the original reader ID on the next client. | [reports][reports] |
| REQ-05.6 | PASSED | The new reader linked to its preceding invocation while completed source work remained visible. | [outstanding][outstanding] |
| REQ-05.7 | PASSED | Recovery preserved the original reader ID and issuance. | [replay][replay] |
| REQ-05.8 | PASSED | Reading a recorded timeout or truncation added a journal read without another send. | [cached][cached], [replay][replay] |
| REQ-05.9 | PASSED | The successful retry preserved the earlier invalid outcome and measurement. | [handoff][handoff], [history][history] |
| REQ-05.10 | PASSED | The transaction probe detected a deliberately held transaction. At HTTP entry the probe was clear and a second writer committed. | [fence][fence], [transactions][transactions] |
| REQ-05.11 | PASSED | The independent reader entered without an open SDK transaction and permitted an unrelated write. | [declaration][declaration], [transactions][transactions] |
| REQ-05.12 | PASSED | After takeover the rejected writer could no longer commit a checkpoint. | [takeover][takeover], [writer][writer] |
| REQ-05.13 | PASSED | With the HTTP receiver paused, a second client read the possible attempt and matched its body and client ID. | [fence][fence] |
| REQ-05.14 | PASSED | Both a rollback and loss of the commit reply stopped transport. Only the committed reservation survived. | [reservation][reservation] |
| REQ-05.15 | PASSED | Both new processes saw the uncertain attempt at entry and after measurement before settlement. | [interruptions][interruptions], [process][process] |

</details>

<details>
<summary>REQ-06 · Record outcomes · AC-06, AC-07, AC-10</summary>

| Requirement | GE-117 | Observation | Evidence |
|---|---|---|---|
| REQ-06.1 | PASSED | Observed error and success records stayed attributable to the corresponding calls. | [outcomes][outcomes], [history][history] |
| REQ-06.1.1 | PASSED | Each interpreter recorded 40 successful attempts in the two-profile comparison. | [handoff][handoff] |
| REQ-06.1.2 | PASSED | The comparison retained all 22 invalid outcomes per interpreter, including the first 12-byte result. | [handoff][handoff] |
| REQ-06.1.3 | PASSED | The provider length stop produced a truncated attempt. | [outcomes][outcomes] |
| REQ-06.1.4 | PASSED | Timeout after entry left the attempt identifiable and uncertain. | [cancellation][cancellation], [outcomes][outcomes] |
| REQ-06.1.5 | PASSED | Cancellation at entry and after HTTP measurement left delivery unresolved. | [cancellation][cancellation], [vendor barrier][vendor-pause] |
| REQ-06.1.6 | PASSED | The receiver error left one failed attempt with the original ID and reported usage. | [fence][fence] |
| REQ-06.1.7 | PASSED | An interruption after a complete HTTP reply left one possible send with matching pending evidence. | [vendor barrier][vendor-pause], [interruptions][interruptions] |
| REQ-06.2 | PASSED | The same two attempts retained the independent wall-clock and monotonic readings. | [clock][clock] |
| REQ-06.2.1 | PASSED | Each attempt had a UTC start even before a reply arrived. | [fence][fence], [clock][clock] |
| REQ-06.2.2 | PASSED | The end timestamp observed before vendor normalization survived later processing. | [outcomes][outcomes] |
| REQ-06.2.3 | PASSED | The controlled elapsed value was 0.125 seconds despite the 12-second wall-clock change. | [clock][clock] |
| REQ-06.2.4 | PASSED | The response envelope matched the keyed receiver bytes. A missing provider ID stayed absent through replay. | [handoff][handoff], [provider][provider] |
| REQ-06.3 | PASSED | The complete result, partial entity and missing output produced three distinct size states. | [outcomes][outcomes], [limits][limits] |
| REQ-06.3.1 | PASSED | The receipt recorded the configured 524,288-byte ceiling on both boundary cases. | [limits][limits] |
| REQ-06.3.2 | PASSED | The decoded HTTP entity count was separate from the UTF-8 output count. | [outcomes][outcomes], [handoff][handoff] |
| REQ-06.3.3 | PASSED | A complete body had an exact count. The partial entity showed at least 19 bytes and an unknown output count. | [measure][measure], [outcomes][outcomes] |
| REQ-06.4 | PASSED | At 524,289 bytes the failed run still retained its single attempt. | [limits][limits] |
| REQ-06.5 | PASSED | The rejected marker was absent from both stores. Journal rows had null response payloads. | [oversize][oversize] |
| REQ-06.6 | PASSED | The oversized return had its own outcome. Neither history nor the failure message contained its raw marker. | [oversize][oversize], [limits][limits] |
| REQ-06.7 | PASSED | Both reads showed possible dispatch before settlement and observed dispatch after it. | [process][process], [interruptions][interruptions] |
| REQ-06.8 | PASSED | The interrupted attempt had a start, no end and no elapsed value. | [interruptions][interruptions] |
| REQ-06.9 | PASSED | The recorded wall-clock values used UTC with a zero offset. | [clock][clock] |
| REQ-06.10 | PASSED | Only the injected monotonic difference controlled elapsed seconds. | [clock][clock] |

</details>

<details>
<summary>REQ-07 · Report measured usage · AC-07, AC-10</summary>

| Requirement | GE-117 | Observation | Evidence |
|---|---|---|---|
| REQ-07.1 | PASSED | The provider report kept the supplied values independently, including zeros and a false cache flag. | [handoff][handoff], [measure][measure] |
| REQ-07.1.1 | PASSED | The first reply named `reported` as the model, distinct from the deployment. | [handoff][handoff] |
| REQ-07.1.2 | PASSED | The first snapshot was `release-2026`. A later omitted snapshot stayed unknown. | [handoff][handoff] |
| REQ-07.1.3 | PASSED | The explicit zero input count survived the first reply. A missing count stayed unknown. | [provider][provider], [handoff][handoff] |
| REQ-07.1.4 | PASSED | The provider's nine output tokens were preserved. | [handoff][handoff] |
| REQ-07.1.5 | PASSED | The completion details supplied two reasoning tokens. | [handoff][handoff] |
| REQ-07.1.6 | PASSED | The prompt details supplied zero cached tokens. | [handoff][handoff] |
| REQ-07.1.7 | PASSED | The reported cache miss remained false and an omitted flag stayed unknown. | [handoff][handoff], [measure][measure] |
| REQ-07.1.8 | PASSED | The profile preserved nine total tokens and four cache-write tokens. | [handoff][handoff] |
| REQ-07.2 | PASSED | Missing counts stayed unknown through logs, replay and draft provenance on both adapters. | [provider][provider] |
| REQ-07.3 | PASSED | The failed HTTP exchange retained the usage supplied with the response. | [fence][fence] |
| REQ-07.4 | PASSED | A stop after measurement preserved the observed zero both before and after settlement. | [interruptions][interruptions], [process][process] |
| REQ-07.5 | PASSED | Absent model and snapshot fields stayed unknown despite the configured profile. | [measure][measure], [provider][provider] |

</details>

<details>
<summary>REQ-08 · Separate history from payloads · AC-08, AC-10</summary>

| Requirement | GE-117 | Observation | Evidence |
|---|---|---|---|
| REQ-08.1 | PASSED | Authorized retention enabled both bodies. Removing either one disabled exact replay. | [removal][removal] |
| REQ-08.1.1 | PASSED | Request availability reflected the request grant, removal and committed reservation. | [removal][removal], [reservation][reservation] |
| REQ-08.1.2 | PASSED | A retained request remained available when the response was omitted or removed. | [removal][removal], [oversize][oversize] |
| REQ-08.2 | PASSED | The independent keyed check reproduced the original identity and refused a substituted body. | [oracle][oracle], [swapped][swapped] |
| REQ-08.2.1 | PASSED | A public attempt ID matched the independent calculation without exposing a dispatch marker or witness. | [reservation][reservation], [reports][reports] |
| REQ-08.2.2 | PASSED | The independent keyed calculation matched protected intent, schema and evidence commitments. | [processing][processing], [oracle][oracle] |
| REQ-08.2.3 | PASSED | History identified DKEX1/HMAC-SHA256 as the mechanism. | [processing][processing] |
| REQ-08.2.4 | PASSED | History retained the original key version even after the local key became inaccessible. | [swapped][swapped] |
| REQ-08.2.5 | PASSED | The workspace backup excluded the private key. The public receipt disclosed only its version and commitments. | [restore][restore], [handling][handling] |
| REQ-08.3 | PASSED | Both removal orders preserved the original run version and all attempt fields apart from availability. | [removal][removal] |
| REQ-08.4 | PASSED | Without the request grant the journal stored no request body. | [authority][authority] |
| REQ-08.5 | PASSED | The raw reply marker appeared in the private payload only with response retention enabled. | [authority][authority] |
| REQ-08.6 | PASSED | With both captures disabled two independent readers still agreed on the reservation state. | [interruptions][interruptions] |
| REQ-08.7 | PASSED | Planted raw data and credential markers stayed out of diagnostics and structural history. | [authority][authority], [credentials][credentials] |

</details>

<details>
<summary>REQ-09 · Identify the observer · AC-09, AC-10</summary>

| Requirement | GE-117 | Observation | Evidence |
|---|---|---|---|
| REQ-09.1 | PASSED | The reader, SDK and provider observations remained identifiable by their separate owners. | [reports][reports] |
| REQ-09.1.1 | PASSED | The decoded entity length and timestamps stayed separate from the provider token report. | [outcomes][outcomes] |
| REQ-09.1.2 | PASSED | The reader's voluntary report appeared once on the parent. The attempts kept their own reports. | [reports][reports] |
| REQ-09.2 | PASSED | An interrupted opaque reader had one unresolved entry and no invented internal attempts. | [declaration][declaration] |
| REQ-09.3 | PASSED | An absent declaration yielded a false safety predicate. | [declaration][declaration] |
| REQ-09.4 | PASSED | Even a safe declaration did not cause an interrupted reader to run twice. | [declaration][declaration] |
| REQ-09.5 | PASSED | The recorded custom descriptor and invocation matched the reader's entry log. | [declaration][declaration], [scenario][scenario] |
| REQ-09.6 | PASSED | The SDK observed the proposal boundary. The independent implementation needed no internal hooks. | [owner][owner], [scenario][scenario] |
| REQ-09.7 | PASSED | The custom reader returned without using the model gateway or recording a provider request. | [declaration][declaration] |
| REQ-09.8 | PASSED | Safe, unsafe, unknown and absent declarations retained their original values. | [declaration][declaration] |
| REQ-09.9 | PASSED | The source distinguished a declaration on the descriptor from its absence. | [declaration][declaration] |
| REQ-09.10 | PASSED | An explicit unknown declaration yielded a false safety predicate. | [declaration][declaration] |
| REQ-09.11 | PASSED | The accepted report matched the sole reader after reopening. | [reports][reports] |
| REQ-09.12 | PASSED | All three attempts kept unknown input counts despite the reader's declared zero. | [reports][reports] |
| REQ-09.13 | PASSED | The voluntary output count stayed unknown while zero input and zero elapsed seconds survived. | [reports][reports] |
| REQ-09.14 | PASSED | A foreign invocation ID produced an invalid return without an attributed report. | [reports][reports] |
| REQ-09.15 | PASSED | An interruption preserved the reader ID, descriptor and failed outcome without a return or self-report. | [declaration][declaration] |
| REQ-09.16 | PASSED | An identical sealed return retained the first report. A changed report failed without altering that attribution. | [reader][reader], [scenario][scenario] |
| REQ-09.17 | PASSED | Nineteen self-reported requests remained distinct from the two SDK requests and three observed attempts. | [reports][reports] |

</details>

<details>
<summary>REQ-10 · Inspect after restart · AC-10</summary>

| Requirement | GE-117 | Observation | Evidence |
|---|---|---|---|
| REQ-10.1 | PASSED | Two new processes reproduced the same saved links before reservation, at entry and after capture. | [process][process], [recovery][recovery] |
| REQ-10.1.1 | PASSED | The reopened invocation referenced the original run. | [history][history] |
| REQ-10.1.2 | PASSED | The reopened reader owned both requests by its original invocation ID. | [reports][reports] |
| REQ-10.1.3 | PASSED | The latest indexed attempt remained linked when its details disappeared. Surviving attempts kept their ordinals and predecessors. | [marker][marker], [history][history] |
| REQ-10.1.4 | PASSED | The observer joined the final outcome to the same ID seen before transport completed. | [fence][fence], [interruptions][interruptions] |
| REQ-10.2 | PASSED | Substitution, removal and loss of the private key all disabled exact replay. | [swapped][swapped], [removal][removal] |
| REQ-10.3 | PASSED | WS-1 registered `discovery_run` revision 5. SQLite stayed at schema 16 and PostgreSQL advanced to 19. | [family][family], [contract][contract] |
| REQ-10.4 | PASSED | The existing run checkpoint and both writer grants fenced updates. The stale owner lost write access. | [writer][writer], [takeover][takeover] |
| REQ-10.5 | PASSED | The existing journal kept its older entries and distinguished new reads from sends. | [historical][historical], [replay][replay] |
| REQ-10.6 | PASSED | The existing scoped claim returned one run under concurrent registration and an interrupted acknowledgment. Missing child keys caused no replacement. | [continuation][continuation-key], [result links][discovery-retry], [competing][competing], [registration][registration] |
| REQ-10.7 | PASSED | Attempt IDs, ordering and uncertainty stayed readable with retention disabled and after payload removal. | [interruptions][interruptions], [removal][removal] |
| REQ-10.8 | PASSED | The independent encoder reproduced all nine published benign examples and byte counts. | [vectors][vectors], [frame][frame] |
| REQ-10.9 | PASSED | Both databases refused the incompatible fixture without changing it. | [sqlite][sqlite], [postgres][postgres] |
| REQ-10.10 | PASSED | Outstanding steps preserved indexed IDs across partial or complete header loss. Deferred review and unreserved mapping each appeared once. | [gaps][gaps], [marker][marker], [outstanding][outstanding], [questions][questions], [mapping batch][mapping-batch] |
| REQ-10.11 | PASSED | A surviving dispatch contradicted a missing reservation. Missing positions after successful cleanup also stayed unknown. | [gaps][gaps], [missing][missing], [marker][marker], [reservation][reservation] |
| REQ-10.12 | PASSED | The two source completions, validated stage and successful mapping batch kept their identities through recovery. | [stage stop][stage-stop], [outstanding][outstanding], [mapping batch][mapping-batch] |
| REQ-10.13 | PASSED | Restricted access limited payload availability. A restored workspace exposed structural facts without the original key. | [authority][authority], [swapped][swapped], [restore][restore] |
| REQ-10.14 | PASSED | Repeated reads preserved the stored revision and invocation counts. The compared SQLite state bytes were unchanged. | [authority][authority], [process][process] |

</details>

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
[approvals]: ../../tests/integration/discovery/test_discovery_intent.py#L132-L143
[processing]: ../../tests/integration/discovery/test_discovery_intent.py#L350-L501
[profiles]: ../../tests/integration/discovery/test_discovery_intent.py#L642-L661
[deferred]: ../../tests/integration/discovery/test_discovery_intent.py#L688-L758
[experiments]: ../../tests/integration/discovery/test_discovery_intent.py#L165-L263
[scope]: ../../tests/integration/discovery/test_discovery_intent.py#L566-L639
[reuse]: ../../tests/integration/discovery/test_discovery_intent.py#L504-L563
[competing]: ../../tests/integration/discovery/test_attempt_recovery.py#L338-L361
[clock]: ../../tests/integration/discovery/test_attempt_recovery.py#L658-L709
[interruptions]: ../../tests/integration/discovery/test_attempt_recovery.py#L479-L497
[reservation]: ../../tests/integration/discovery/test_attempt_recovery.py#L44-L94
[outcomes]: ../../tests/integration/discovery/test_managed_receipts.py#L214-L271
[handoff]: ../../tests/integration/discovery/test_managed_receipts.py#L478-L558
[fence]: ../../tests/integration/discovery/test_managed_receipts.py#L561-L617
[limits]: ../../tests/integration/discovery/test_schema_discovery.py#L289-L319
[repair]: ../../tests/integration/discovery/test_schema_discovery.py#L463-L511
[outstanding]: ../../tests/integration/discovery/test_schema_discovery.py#L1783-L1829
[historical]: ../../tests/integration/discovery/test_discovery_history.py#L307-L357
[removal]: ../../tests/integration/discovery/test_discovery_history.py#L104-L158
[authority]: ../../tests/integration/discovery/test_discovery_history.py#L162-L252
[oversize]: ../../tests/integration/discovery/test_discovery_history.py#L255-L304
[declaration]: ../../tests/integration/discovery/test_connected_pipeline.py#L633-L664
[reports]: ../../tests/integration/discovery/test_connected_pipeline.py#L668-L704
[missing]: ../../tests/integration/discovery/test_checkpoint_integrity.py#L331-L365
[restore]: ../../tests/integration/sdk/test_maintenance.py#L1051-L1083
[pages]: ../../tests/integration/sources/test_docling_sources.py#L389-L443
[replay]: ../../tests/integration/discovery/test_attempt_recovery.py#L583-L655
[restart-draft]: ../../tests/integration/discovery/test_discovery_recovery.py#L297-L363
[renewal]: ../../tests/integration/discovery/test_discovery_lease_takeover.py#L231-L310
[declined]: ../../tests/integration/discovery/test_attempt_recovery.py#L237-L319
[ordinal]: ../../tests/integration/discovery/test_discovery_intent.py#L63-L71
[swapped]: ../../tests/integration/discovery/test_discovery_history.py#L360-L409
[credentials]: ../../tests/integration/discovery/test_discovery_history.py#L503-L546
[stage-stop]: ../../tests/integration/discovery/test_attempt_recovery.py#L755-L786
[registration]: ../../tests/integration/discovery/test_attempt_recovery.py#L712-L752
[cancellation]: ../../tests/integration/discovery/test_attempt_recovery.py#L403-L442
[cached]: ../../tests/integration/discovery/test_discovery_history.py#L413-L465
[marker]: ../../tests/integration/discovery/test_attempt_recovery.py#L790-L851
[key]: ../../tests/integration/discovery/test_discovery_intent.py#L74-L129
[provider]: ../../tests/integration/discovery/test_managed_receipts.py#L735-L812
[questions]: ../../tests/integration/discovery/test_schema_discovery.py#L1833-L1881
[mapping-batch]: ../../tests/integration/discovery/test_schema_discovery.py#L1564-L1601
[mapping]: ../../tests/integration/discovery/test_schema_discovery.py#L1529-L1561
[reopened-review]: ../../tests/integration/discovery/test_schema_discovery.py#L640-L722
[gaps]: ../../tests/integration/discovery/test_attempt_recovery.py#L855-L925
[continuation-key]: ../../tests/integration/discovery/test_discovery_intent.py#L266-L283
[rejected]: ../../tests/integration/discovery/test_managed_receipts.py#L818-L880
[nested-capture]: ../../tests/integration/discovery/test_discovery_history.py#L550-L597
[discovery-retry]: ../../tests/integration/sdk/test_workspace_record_identity.py#L963-L1044
[focused]: ../../tests/integration/discovery/test_focused_omissions.py#L153-L206
[settlement]: ../../tests/integration/discovery/test_attempt_recovery.py#L108-L170
[vendor-pause]: ../../tests/integration/discovery/test_managed_receipts.py#L662-L730
