# Find the first change in a reader's answer

A quote estimates USD 80 for freight. The invoice charges USD 95. In the
[synthetic page](../../benchmarks/diagnostics/freight.py), these are cells A2
and B2 of one record. The compact path issues them as E1.1 and E1.2. The
direct request receives both values in the parsed table. A review case is a
proposal. Reopening one does not imply a person approved it.

[#171](https://github.com/prague-engineering/domain-kernel/issues/171)
covers the offline tools. The live comparison belongs to
[#104](https://github.com/prague-engineering/domain-kernel/issues/104).
All distributed responses and intermediate perturbations are **synthetic**.
The 72-assignment technical comparison is **blocked** until the maintainer
approves a new plan and the host records separate data, execution and
reproduction grants. No result here selects a method.

## Run the installed reader offline

Prepare a private checkout with Python 3.13 and the locked dependencies.
Pydantic Evals is a required maintainer dependency. Keep the evaluation
environment free of telemetry exporters and deny network access.
The separate installed comparison API belongs to #90.
From the repository root, use a new directory for each capture. Prepare the
wheel and environment before denying network access. The commands assume a
POSIX shell and a checkout with the same SDK content as the pin below.

```sh
uv build --no-sources --wheel --out-dir local/wheels
UV_PROJECT_ENVIRONMENT=local/installed uv sync --locked --no-install-project --extra documents --extra ontology
uv pip install --no-deps --python local/installed/bin/python local/wheels/*.whl
local/installed/bin/python -c 'import domain_kernel; print(domain_kernel.__file__)'
local/installed/bin/python -B -m benchmarks.diagnostics capture local/freight
```

Record the printed SHA-256 separately. For a saved capture supply that
digest as `PIN`. On macOS apply the host network restriction shown here.
On other hosts run in a network-disabled container or VM with a read-only
input mount. Do not use a model gateway or start another capture to reread.

```sh
/usr/bin/sandbox-exec -p '(version 1)(allow default)(deny network*)' \
  local/installed/bin/python -B -m benchmarks.diagnostics replay local/freight "$PIN"
local/installed/bin/python -B -m benchmarks.diagnostics scorecard
```

The [capture command](../../benchmarks/diagnostics/__main__.py) checks a
digest of the installed SDK before and after the cases. For each file in
path order it hashes the UTF-8 relative path, a zero byte and the binary
SHA-256 of the file. It excludes Python cache directories. The SDK with
[#85 execution limits](https://github.com/prague-engineering/domain-kernel/issues/85)
has aggregate SHA-256
`d8b44b519e476eda23fc8e1d780bf1cb99688b1d20654fc24bb07b823377e0c1`.
The wheel used to requalify the synthetic requests has SHA-256
`c569b69a4e29bc7c2e41c5f26315085c87566eebae6376af7531196db7879303`.

For historical captures, the aggregate SHA-256 at
`763b9c7b3a409ed1cf55167fc3a11766c15a6dfe` was
`d8c5b0a7f4d531e522f4e60a8a7aafa239207e25f152e92a3a905bac3628a251`.
The installed CSV parser in `sources/infrastructure/docling_tables.py`
has SHA-256 `fcf0d085a812bb3263d27fe3ad1d077ba71ded0de91be951421fc16d89649a51`.
That earlier wheel had SHA-256
`ae0653372c3ce6d1b94248b62173b1c018f89679cc1a236c5f24028c29369ab0`.
Requalify changed builds, captures, schemas and prompts before a comparison.

Replay emits the original row digests followed by a Pydantic Evals
`TableResult` in JSON. Match the opaque IDs in assignment order. A compact
positive control has two calls and a direct positive control has one.
Both recover two amounts. The reversal recovers neither. A malformed
response retains its attempts and delivery status. A measured empty
proposal and an absent proposal can both have zero assigned recall.
Only the former supplies an observed inventory.

Read `frozen.json` before `series.json` in each `synthetic.freight.v4` capture. The latter preserves every attempt
including raw text, the actual serialized SDK request, elapsed nanoseconds,
nullable usage and final blind proposal. Generated IDs and clocks vary.
Keep this directory private. A missing seal means capture did not finish.
Keep the partial directory and its original assignments. Each private workspace records `attempts.json`
and any available `terminal.json` before interpretation. The ledger records
an absent submission as missing. Rerunning creates a new series.

| Installed control | First observation and independent check |
| --- | --- |
| Positive | The compact draft and whole-graph check complete. A fresh SQLite client sees both concepts. The direct structured proposal also preserves both. |
| Reversed | The input still contains both original roles. The scripted raw answer assigns 95 to the estimate and 80 to the final amount. Both reversed meanings survive reopening. |
| Worsened | The first answer is correct. The whole-graph edit reverses both meanings. Reopening confirms the damage. |
| Targeted repair | A grounded missing link triggers a third send. The whole-graph pass preserves both roles. The targeted edit reverses them and SQLite retains the change. |
| Partial and dropped | An upsert of the final concept leaves the estimate intact. An explicit drop removes the estimate at review. |
| Conflated | The scripted draft reduces the two concepts to one. The first loss appears at raw output. |
| Unissued witness | The first answer retains both meanings. The estimate cites an unissued span. Only the final charge reaches the automatic check and survives reopening. |
| Off-topic question | The estimate cites the right span and names a question outside the assigned scope. It is missing in the draft shown to review. A no-op review adds no second loss. |
| Malformed review | Invalid JSON after a good draft is a failed check. The saved proposal remains inspectable. |
| Recovered draft | The first raw response fails. A retry supplies both roles and review confirms them. |
| Rejected check | An absent example with an unissued witness leaves review incomplete. The original correct proposals remain visible. A missing example with issued witnesses can use the SDK fallback. |
| Malformed | The same incomplete JSON produces four compact attempts and one direct attempt. The first response remains visible. Downstream work that stopped is marked not reached. |

The [integration tests](../../tests/integration/tooling/benchmarks/test_reader_diagnostics.py)
check the actual [paired harness](../../benchmarks/procurement_run.py).
They count scripted transport arrivals separately from SDK requests.
On a fresh compact run, count sends per request ID. The SDK keeps
the attempt ordinal out of the prompt. After reopening, compare the ID,
stage and ordinal to the [durable history](../architecture/discovery-and-reconciliation.md#inspect-a-possible-send).
The recovered draft has two attempts on one request. Review starts at
one on a separate request. A journal read adds no send.
No observation establishes an HTTP request, provider-side retry count or
live cost. Zero scripted charges and zero reported input tokens are
distinct from unknown output tokens and unknown provider context usage.
The synthetic compact requests carry a 300-second timeout and a 2,048-token
output ceiling. The direct request retains 600 seconds and 65,536 tokens.
The earlier compact templates used 600 seconds and left the output ceiling
to the provider. These SDK settings establish no provider limit. Missing
effective per-send limits preclude a matched claim.

The [long-table control](../../tests/integration/tooling/benchmarks/test_diagnostic_selection.py)
issues 19 parsed records to orientation. Only the first two reach the
draft. Verify the estimate and charge in the first, the unrelated
storage text in the second and the absence of the other 17. To reproduce
the O2 mechanism, this test adds contradictory quoting requirements to a
detached copy of that draft request. Its outer instructions and groups
stay fixed. The context digest changes. No such change is sent to the SDK.
The O4 role control, missing example, long table and instruction challenge
are exposed development relatives. The stipulated cases below supply
the exception, negative and ambiguous controls. The register unit tests
use placeholders for gate testing. Those placeholders confer no coverage.

## Read the rows and reproduce the controls

The [v3 row contract](../../benchmarks/diagnostics/trace.py) works without
the public evaluation runner. In `rows.json`, join the shared key of each
trace to each row. The key contains family, variant, source, parser and capture
digests, question, arm, named profile, run, observable and origin. Each row
adds phase, stage, state, reason, outcome and the observed value, witness,
receipt and duration if available. A null receipt or time is unavailable.
An empty observed value against a required answer is an omission.
Keep original provenance when reading a saved series. Record the reread
as a separate replay with zero sends.

The inventory orders source, parse, selection, issue, raw answer,
raw citation checks, span binding, normalization, automatic review, targeted
repair, final admission, reconciliation, human review and reopening.
The first citation observation checks issued witnesses on the original raw
response. Compact binding and connectivity filtering precede the normalized
draft shown to review. Their internal result is unobserved in this fixture.
A valid citation followed by a missing fact in that draft bounds the loss
between those observations. No additional damage follows from an unchanged
automatic check. Direct has no compact binding, SDK admission, reconciliation,
automatic review or repair. Check the direct proposals against the same
evidence and consumer tests. No direct SDK model is invented.
Neither path exposes every intermediate checkpoint. Admission and
reconciliation always belong to the terminal phase. An adverse repair
can reverse the two charges while the first draft stays correct.
Read earlier v1 and v2 rows with their recorded revision and inventory.
The old v2 phase inherited the first-pass label at both terminal
checkpoints. Preserve those original bytes and report the limitation.

- **Observed** means a reading exists. An explicit error is **failed**.
- **Unobserved** means applicable evidence is missing. **Not reached**
  follows a stop. **Not applicable** requires a frozen absence or a known
  false branch condition. An unknown condition leaves a gap.
- Follow the first transition away from the expected value. Keep later
  changes even after a recovery. Track newly missing and unexpected facts
  separately from reversals of surviving roles. Retain the identity of
  each reversed pair across unrelated omissions and recoveries. With
  repeated values count only demonstrated reversals. Restoring a subset
  alone adds no defect. A failed operation records work and cost. It
  cannot establish semantic damage. Carry the last interpretable value
  across that failure. If a new difference appears after the gap, report the last
  observed boundary and first known change. Rank confirmed exact changes by severity,
  distinct affected families and stage name. A gap cannot confirm a cause.

The separate [stipulated controls](../../benchmarks/diagnostics/controls.py)
hold the source, expected roles and condition fixed and vary one checkpoint
or a declared combination. The v3 bundle for the requalified reader has
SHA-256 `5cc4bbc7bd4c518364c9631a200f2107731111d590a83bb5acb0499a55b64ea9`.
Only its SDK digest changed. The earlier bundle has SHA-256
`01fbb79a9e3121a7b268b9afd99e2d8467848af97cce3206eeb9ef8a3dd9ca07`.
Compare the positive row with the selection, adjacent and gap variants.
Selection drops a holiday condition. The adjacent case also reverses roles
at issue. With selection unavailable, attribution spans parse to issue.
These examples test attribution independently of the installed reader.
For #90, #105 and #106 preserve both digests, the unmodified rows, reasons,
defect counts and the distinction between recorded and stipulated inputs.
All variants share one exposed family. No independent regression slot follows.

## Check a proposed study

Apply the [benchmark methodology](discovery-benchmark-methodology.md).
Use [Protocol and Register](../../benchmarks/diagnostics/protocol.py) under
the custodian's current revision lock. A host must authenticate people,
permissions and times independently. Digest equality cannot establish
who signed. Require rights, common ancestry and access logs, separate
independent keys and negative probes. Send only `Register.redacted()`
and its custodian-approved revision to #91. Keep exposed mortgage,
missing-example and related control families in development. Exclude
validation and protected inputs.

Freeze one versioned manifest before any comparative results. Use one
exposed fictional family each for charge roles, a holiday exception, a
forbidden fee, competing payers, a long table with a nearby note and
conflicting embedded instructions. Preserve a paraphrase, a changed role
and a support deletion as siblings outside the matrix. Keep the historical
quotation versus span conflict and missing review example separate too.

Use three fresh cold trials per family and method on each of the named
hosted and local profiles. Within each profile counterbalance which arm
runs first. One independent verifier repeats a separately listed balanced
subset on both profiles under a new grant. Give every position a unique
blind identifier. Repeats never add families. Freeze the technical veto,
limits, prices, uncertainty treatment and stopping rule. Keep approvals
outside ordinary discovery. One maintainer may take technical responsibility.

A proposed register can have pending rights and ancestry flags. Seal
`Register.plan_digest()` for the proposal. This covers everything except
those two clearances. Use `Protocol.verify_tasks(record)` and
`Methods.verify(plan, register)` to check a draft offline. Before release
require affirmative clearance for every family and a separate M06 receipt
for the exact cleared register digest. Check [Study.preflight](../../benchmarks/diagnostics/study.py)
against the latest register under lock before every use.
A changed input, exposure, rubric, rate or limit requires a new prospective
approval. The host enforces M11 dispatch, time and spend limits before
each attempt. This auditor cannot grant authority or stop a transport.
Preserve live, synthetic, historical, replayed and recovered records separately.

The host freezes each variant's ordered triples of question, observable
and expected-answer digest in both methods. Freeze the corresponding
output kinds as well. `Method.expectation_pin()`
must match the register. Use a distinct random 24-character lowercase
hexadecimal grading ID per task and the same value as its private
trace run ID. Preflight excludes prior access to any relative. Match
evidence, schema meaning, model, decoding, order and limits, including
selection. Extraction-only comparisons also require identical retrieval.
Refuse over-window work without truncation. Preserve every failed assignment.

Freeze one [input map](../../benchmarks/diagnostics/parity.py) per
variant before the arm templates. Bind its digest to the register's
`inputs` and its ordered question digest to `questions`. For each passage
independently verify the parsed text and the SDK span rendering against
the same citation metadata. Record both text digests and the digest of
the normalized input group without the text. Match purpose, date, roles,
source owners, question IDs and text. For multiple sources bind each
`Role.source` to the packet's source name and `Role.revision` to its
full lowercase SHA-256 digest. Check effective dates and both sides of
supersession against the exact captured revisions. The direct request
identifies the older source by name. Compact carries its revision record.
Check the original ordered groups
for direct and orientation. Only end-to-end orientation may narrow the
draft window. Match the first review to that window. For a targeted
repair in an end-to-end comparison, the installed SDK can select a new
ordered subset from the same signed inventory. Require the exact text
and citation pair for every passage. Independent replay must reconstruct
that choice from the actual earlier exchanges. Withhold credit for an
unsupported projection.

Verify the actual SDK envelope at each send. The stage template covers
the fixed fields, ordered text, source roles, citation locators and limits.
It excludes run-specific IDs and acquisition times, attempt numbers and
the changing draft, read-only list and gap records in review requests.
For an end-to-end study that uses orientation, separately sign
`Specification.from_payload(payload, selected_window=True)` from the
approved draft and review templates. Do the same for an optional targeted
repair with a variable window. This pins the fixed instructions, schema,
scope and settings while leaving the plan, vocabulary, original passage
numbers and selected groups to the approved SDK and material checks.
Use exact groups for orientation, direct and fixed retrieval. Never use
a variable template for extraction-only claims. Preserve the complete
envelope and independent arrival record even for changing fields.
The SDK omits a null file listing version from its record. The comparison
does the same for the evidence and its processing source. It retains any
supplied listing version and keeps the original request bytes intact.
For each returned or truncated response, retain the SHA-256
of the reported endpoint's exact UTF-8 bytes separately from the authorized
endpoint. Record a separate transport endpoint digest for each observed
attempt. Match both records to the signed profile. Withhold a comparison
on conflict or unavailable confirmation.
Never put credentials or sensitive parameters in a route identifier.
Record the provider's effective output allowance separately for
each attempt. Withhold an unmatched or missing receipt. A small response
does not establish the size of the allowed window. Check deadline and
byte opportunity against both SDK caps and independent host limits.

Declare required logical passes in order. Compact needs
`schema-compact-draft` and `whole-graph`, preceded by
`schema-compact-orientation` when required by the input. A grounded gap
adds `targeted`. Keep the initial question set and IDs. A targeted
pass includes only the original positions and texts of the missing
questions, in order. Verify that subset against the recorded gaps and
independent replay. Only those questions receive a repair observation.
The two edits share a provider schema and each needs its
own returned response. Direct needs one `procurement_direct` send. Bind
raw and edit readings to their SDK attempt identities. Preserve failures
and missing receipts even if the terminal summary claims success.
The installed harness checks unique direct IDs and counts proposals
plus clarifications against its 128-item limit. Each compact edit has
one attempt. A later successful draft never overwrites the first return.

### Verify what reached review

With separate input and reproduction rights, use
[`reconstruct`](../../benchmarks/diagnostics/reconstruction.py) in a
fresh workspace under host network denial. Pass the approved packet,
authorized input root and the original work record. This check calls
the installed paired harness with recorded outcomes only. It has no live
transport. It differs from `replay`, which only reads sealed rows.
Reconstruction requires every SDK request in sequence, including
the actual changing draft, grounded gaps and attempt number. It ignores
only per-run identities and acquisition metadata. Replay a truncated
completion as an SDK error, preserving its fragment if present. Match
its endpoint digest before supplying the recorded provider metadata.
A nonretryable inference failure or retryable dispatch denial can leave
an inspectable handoff. In the resource limit control the installed SDK
records an uncertain dispatch and admits no partial draft. Reconstruct
only the observed exception and empty result. Reject provider metadata
on a failure with no response. Preserve the error type and retry decision without
copying a provider message. Keep the failed edit and any confirmed
harm in that handoff. Never interpret a fragment as a complete return.
An unclassified failure, unexplained request or different review input
cannot supply a reconstruction. A local reconstruction cannot establish
whether an uncertain dispatch reached the provider.
Keep a failed reconstruction as a limitation alongside the original.

Have the independent host supply this reconstruction in the witness.
Keep the [complete neutral models](../../benchmarks/diagnostics/views.py)
at automated handoff, human confirmation and reopening. Use
`View.from_blind` on each complete output, including unexpected claims,
conditions, ordered references, rule details, quotations and clarifications.
Reconstruction must agree with the entire handoff. Compare the reviewed
and reopened records by their typed JSON. A Boolean condition and an
integer condition differ even for true and 1 or false and 0. Validate
the nested proposal, rule and citation types before conversion. A missing
model differs from a model with no items.

For every nonempty canonical value in the first answer, handoff, human
review and reopened result, an independent reader supplies a `Link` in
trace, stage and value order. Record the kind, one-based position and
full literal meaning or clarification. For raw direct answers use proposal
order. For raw compact answers count concepts then relationships. At the
other checkpoints use the neutral proposal order. Number clarifications
separately. Normalize concept IDs before comparing ordered relationships,
then normalize rule references. Withhold an ambiguous reference. An
empty answer has no link. A contrary mark for the same fact at that
checkpoint leaves the judgment unresolved. Require coverage in both
directions, including the first response. Every delivered item needs
a corresponding mark. Count each emitted claim once. For example, a
third proposal can appear in the same trace as a required claim or have
its own mark `p3` under the question. Bind it to the actual position,
kind and quotation. It adds no required meaning. A verified unsupported
claim stays in the precision denominator. It contributes no link without
an anchor and one unsupported link with a resolvable but irrelevant anchor.
Only a separate confirmed consequential judgment adds this veto.
An absent judgment leaves coverage incomplete. Keep attributable signed
harm, including a verified omission when a different observable is missing.
Independent assessors must still judge the semantic mapping, source
support, missing facts, ambiguity and negative probes. Withhold an
unrepresentable projection. Recheck the authorized snapshot separately
before reconstruction and preserve original and replayed records apart.

Release only the neutral `Submission.packet()` and authorized reference
material to each judge. The packet keeps source, revision and locator.
It points both judges to the same approved source display in place of
method-specific quote formatting. Retain the literal quotes privately.
An independent custodian checks all literal matches at the cited
locations, records `quotations_match` and screens the packet, including
free text and citation styles, for method disclosures. Record
`screened_at` after observation and before any vote. If support is
uncertain, withhold credit. If a necessary detail reveals the method,
withhold the packet and record why.
Use one observable per independent fact. Preserve an empty value for an
omission and the exact signed observable ID for its grade. Record the
packet digest as the submission output digest. The allocator binds votes
to the private pre-vote `evidence_digest()` without showing work metadata.
Supply independent host `Witness` records to reconciliation, including
the sealed submission, packet, build, task, tools, inputs, negative probes
and actual start and stop times. Run assignments serially in the sealed
order. Measure `handoff_ns` from task start to availability of the
automated answer on the same monotonic clock. SDK work must fit before
handoff. Record environment setup separately and include waiting in
elapsed execution. Measure to the actual stop. Cancellation, refusal,
partial output or timeout has no successful completion time.
No stage duration can exceed the task duration. Raw and edit times,
when present, must equal the corresponding send duration. A response
containing checks alone cannot change an observed model value.

For each successful edit and applicable fact the independent observer
reads the actual issued draft, applies only the proposed delta and
records the two canonical values in an
[EditMark](../../benchmarks/diagnostics/observations.py). Bind the
question, observable and phase to the full `Attempt.exchange()` digest.
Keep these marks separate from the blind checks and from the submitted
trace. Do not copy the candidate reading as an independent expectation.
Check the mark against the preceding checkpoint and observed result.
A missing, repeated or conflicting mark leaves the effect unverified.

### Reconcile the technical comparison

Use the [source checks](../../benchmarks/diagnostics/grading.py) before
interpreting the two preassigned blind recommendations. Only external
observations can establish the checked facts. Retain the source extracts,
independent answer key, checks, access records and both original votes.
An author cannot grade their output. Keep the method and peer record
hidden through the initial seals. Keep the method hidden through any
decision. Record model assistance and its limits. Agreement alone cannot
settle a disputed fact. Only a separate, documented maintainer decision
bound to the independent key and the disputed field and observable can
resolve it. Withhold judgments outside the maintainer's competence.
An unrelated gap, disagreement or later correction cannot reverse
confirmed critical harm. A signed critical omission, integrity regression
or consequential unsupported assertion vetoes the affected method in
that profile even when the other method also fails.

Supply the [frozen reference](../../benchmarks/diagnostics/metrics.py)
for each method in a live plan. Use the existing procurement targets and
literal anchors, ordered consumer answers and a separate digest for the
negative probes. A claim needs its meaning and all required locations.
For a novel equivalent wording, the trusted witness must supply the
`equivalence_basis` digest of the independently checked mapping, exact
source and output, rationale and any required decision. Keep this
record in custody. A label match or a model suggestion gives no credit.
Retain unsupported extras in the emitted count. Leave ambiguous claims
unresolved. Check required abstentions and count unwarranted ones.

The [SDK projection](../../benchmarks/diagnostics/metrics.py) binds an
independent #88 case to the frozen register of source revisions, locations
and literal excerpts. Its line numbers address that index. They cannot
establish original document offsets or replace source verification.
#89 measures the pending handoff, reviewed and reopened views separately.
Keep the first answer and earlier stage checks on their actual trace.
Record resolution, link support and sufficient claim evidence separately.
Retain ambiguous identities and the reason for withholding a measurement.
The negative probe record and ordered consumer answers remain separate
checks. There is no default consumer threshold in this study.

Seal a `Ledger` with the protocol digest, session receipt, batch identity,
submissions and independently retained witnesses. Use a fresh external
attempt ID per SDK send and check actual provider receipts when available.
The repeat grant carries the primary attempt IDs and any provider keys
in `provider/<profile>/<receipt>` form. Recheck serial start and stop
times against the manifest. A failed SDK edit needs a matching dispatched
exchange. An absent, refused or mismatched send leaves a gap. A genuinely
unneeded targeted pass stays inapplicable.

Call `Study.replay(payload=payload, expected_digest=pin)` with the
custodian's independent ledger seal. It validates canonical bytes and
calls the same `Study.reconcile` used for initial analysis. It performs
no dispatch. Use one report per profile and batch. From an asynchronous
caller, use `await asyncio.to_thread(study.replay, payload=payload, expected_digest=pin)`.

The [evaluation boundary](../../benchmarks/evaluation.py) creates one
native case per assigned ID, including unstarted work. It allows one
evaluation, one case at a time, with task and evaluator retries disabled.
Only an opaque ID, delivery state, assessment coverage and approved
measurements reach the framework. A failed task, missing check, invalid
identity or failed report blocks evaluation. The evaluator checks the native
table title, columns and every typed cell before returning a detached
`TableResult`. The complete report and its annotations stay internal.
Inspect the affected IDs on `EvaluationError` and preserve the original ledger.

Pass `export=reports.append` to `study.replay` to collect the native
table as JSON in a private list of strings. Keep each `ProfileReport`
with its protocol digest, SDK scoring and framework versions. Store the
sealed ledger and independent digest separately. Without Pydantic Evals,
read the private record using `Ledger.model_validate_json(payload)` after
checking its external digest. Reading alone confers no verification.

Full stage counts require the identities of every verified observable
to equal the frozen scope. A transition requires both endpoints.
Two equally incomplete sets cannot establish a tie. Confirmed omissions
remain measurable, even if an unrelated allegation is pending. A
contradicted failure leaves a gap. A verified failure makes all-trial
success false even alongside unknown work. For example, a wrong consumer
answer remains wrong when the next answer is absent. The missing position
appears in `limitations` and the assignment stays in `missing` even with
a completed source grade (`Assessed`). Without a confirmed failure, an
unanswered requirement leaves success unknown.

A disputed claim stays in the emitted count even if its mark disappears.
An uncited disputed fee leaves claim precision and sufficiency unknown.
The two verified citations still give support of 2/2. If the fee has a
contested citation, withhold link support until that judgment is resolved.
Once confirmed irrelevant, the third citation changes support to 2/3.
For procurement, read `t4` as the fourth target and `p1` as the first
proposal. An unmatched target affects a proposal through the grade's
target reference. Equal ID strings alone establish no association.
Inspect `support_gaps` alongside raw counts. Use the published rates for
comparisons. Missing or invalid marks cannot establish unsupported claims.
Unmatched opportunities block semantic differences. A contradicted clock
withholds the affected times. Neither a missing semantic trace nor a missing
handoff timestamp erases independently verified usage.

- Inspect `findings` for each trial, its limitations, raw checkpoint
  numerators and denominators, measured resources, review fixes and
  regressions. A zero denominator has no rate. Missing work stays in
  the assigned count. Distinguish technical completion from a successful
  answer. When review and reopening are unavailable, compare the supported
  proposals using `handoff_success`. Leave later stages unavailable.
- Use `series()` for within-family ranges and missing values by method.
  Compare `pairs()` for the same family and trial, direct minus compact.
  Missing or unmatched comparisons have no difference. Keep the original
  failure costs. Report every trial and the families meeting all repeats.
- Use `ranking()` only for confirmed exact losses. Read the trace digest
  and affected family from each finding. Order stages by worst confirmed
  severity, then distinct affected families and stage name. Retain bounds
  and disputed observations separately. A synthetic bundle ranking only
  describes scripted controls.

Hand the sealed common rows, source map, ranks, limitations, and the
unchanged subject and protocol identities to #105 and #106 under custody.
A fresh verifier independently recomputes all counts before comparing
the separately authorized repeat. Record changes in outcomes and costs
without requiring identical replies. Preserve the row meanings for #90
and #93. No population inference or final quality threshold follows.

## Check the historical reader

In a fresh private directory export only the pinned SDK from trusted Git
history. Use the same host network restriction for verifier and child.
The new [miniature](../../benchmarks/diagnostics/miniature.py) does not
execute a bundle script. It checks the complete Git export and imports
the old local response decoder in a separate interpreter.

```sh
mkdir -m 700 local/pin
git archive 794dd04b3a5a84cf22a63cea87a53168c6c925dc src/domain_kernel | tar -xf - -C local/pin
/usr/bin/sandbox-exec -p '(version 1)(allow default)(deny network*)' \
  local/installed/bin/python -B -m benchmarks.diagnostics.miniature
```

The [manifest verifier](../../benchmarks/diagnostics/archive.py) checks
the whole isolated inventory and owner-only permissions before opening
any payload. It rejects links and rechecks file identity before releasing
the same digest-verified bytes. Absent archive means unavailable. Missing
or renamed members and group access allow zero payload opens. A changed
digest or replacement allows no decoder call. The valid miniature opens
two payloads and decodes two replies. Observe network attempts independently
of these checks. The miniature exercises response decoding only.

The [public scorecard](discovery-v23-scorecard.json) and
[original account](discovery-v23.md) retain their original bytes.
Both first and terminal results give the same provisional single-assessor
coverage within each series. Only four original packets had PDF checks.

| Series | Rows | Reviews finished | Meanings | PDF checks | Calls | Tokens |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Original | 12 | 3 | 46/60 | 5/17 | 27 | 891,632 |
| Example fix | 3 | 3 | 10/10 | Unmeasured | 6 | 86,787 |

Private reproduction is **unavailable and unreproduced**. Historical O3
reports 139 manifest entries, five offline reply checks and 65 reopened
cases on 173 pages. These are separate recovery observations. With distinct
permission, have the custodian inventory and hash all 139 isolated copies,
verify exact bytes before semantic access, replay each saved reply with the
pinned reader and compare reopened cases and pages independently. Keep
results and reviewer sign-off separate from both measured series. Never
execute code supplied with the payloads. The
[schema-14 incompatibility](dk1-004-workspace-compatibility.md) and
[removal of legacy decoding](https://github.com/prague-engineering/domain-kernel/commit/e04e37de7bca95ffb07a3b857c205eb85d006215)
remain historical evidence. The supported SDK retains wire 2.0.

## Audit decisions for the offline tooling PR

On 30 December 2026 the maintainer renewed the two existing dependency
decisions for [#171](https://github.com/prague-engineering/domain-kernel/issues/171)
after the document intake change merged. The
[scope check](../../development/audit_scope.sh) requires
[PR #172](https://github.com/prague-engineering/domain-kernel/pull/172)
from the same repository's `feat/104-reader-diagnostic-baseline` branch against
`763b9c7b3a409ed1cf55167fc3a11766c15a6dfe`, or the first main run
for its verified merge. It checks the benchmark tree and Python inputs.
Raw local audits remain strict. Neither decision changes a version pin,
release cooldown, publication permission or study authorization.

| Finding | Exposure and reason for limited acceptance | Stop accepting |
| --- | --- | --- |
| [Pillow 13.0.0](https://github.com/advisories/GHSA-rr9w-vmjp-9cg9) | ImageMath can crash on some integer operations. The optional document profiles install Pillow transitively. The scripted reader uses controlled CSV input and no image arithmetic. No fixed release was available. | 7 January 2027 at 00:00 UTC, or earlier on a changed advisory, release or fix. |
| [minimatch 11.0.10](https://github.com/advisories/GHSA-p9q2-3w37-w9wr) | Crafted patterns can consume excessive CPU. The 65 affected paths are confined to ESLint documentation tooling with repository-controlled globs. Version 11.0.25 is still within the seven-day cooldown. | 1 January 2027 at 21:29:13 UTC, or earlier on changed registry, advisory or dependency evidence. |

The [Python audit](../../development/audit_locked.sh) and
[installation check](../../development/consumer_install/pillow.py) bind
Pillow to the reviewed release. At revision `7b6c5555`, the documentation
audit (`development/audit_docs.sh`) printed the raw finding and checked
the exact graph and release times. Other findings remained blocking.
The pre-delivery controls covered
[Pillow](../../tests/unit/tooling/test_pillow_exception.py) and minimatch
(`tests/unit/tooling/test_minimatch_exception.py` at the same revision).
Retire the dispositions after the integration
run. Any further change requires a fresh decision or clean audits.
