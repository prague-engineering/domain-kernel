---
schema_version: 1
id: dk1-003-data-handling-bcddcad2e40f
type: verification
created_at: "2026-12-27T12:47:00Z"
producer:
  skill: application-verification
subject:
  work_id: DK1-003
  base_revision: 4f9f2a68e95e4ee3d5b49d67107bd8e3c6b84d6a
  workspace_state: dirty
  change_reference: "sha256:bcddcad2e40fb050c9906114a52a3538176c9cbe5973be006d54a7c137e24c78"
tags: [discovery, storage, offline, authorization, replay]
references:
  - {kind: issue, ref: "https://github.com/prague-engineering/domain-kernel/issues/76"}
  - {kind: prerequisite, ref: "https://github.com/prague-engineering/domain-kernel/pull/154"}
evidence:
  - {kind: contract, ref: docs/architecture/data-handling.md}
  - {kind: test, ref: tests/integration/discovery/test_managed_delivery.py}
  - {kind: test, ref: tests/integration/discovery/test_freight_data_handling.py}
  - {kind: test, ref: tests/unit/discovery/infrastructure/test_journal_policy.py}
  - {kind: test, ref: tests/unit/sdk/test_data_policy.py}
  - {kind: test, ref: tests/integration/discovery/test_proposal_extraction.py}
  - {kind: test, ref: tests/integration/sources/test_exact_capture_access.py}
---

# DK1-003 verification

**PARTIAL.** This historical record covers local developer observations for
[#76](https://github.com/prague-engineering/domain-kernel/issues/76) on the
pre-review working tree identified below. Review subsequently found gaps
in copy removal, statement classification, guidance reads, dispatch recovery,
store reporting and host limits. The implementation PR reports the regression
results for the revised code. The verdicts below apply only to the earlier candidate.
The second-principal check, remaining matrix checks and independent acceptance
are open. No live model, protected fixture, publication to a service or GitHub
write was used. All receiving services returned synthetic results.

The issue body reviewed on 27 December 2026 has SHA-256
`a09835c1f30d45149ec408330349acb7ec4afdc3bb970e5044112e35bcba0302`.
Excluding 15 parent headings leaves 147 binding requirements and ten ACs.
The implementation baseline includes [#154](https://github.com/prague-engineering/domain-kernel/pull/154).
It preserves [the #75 identity cut](dk1-002-installation.md) and does not
restore acceptance of unbound checkpoints. The four product choices are
documented in the [data-handling guide][guide].

## Temporary Pillow disposition for PR #156

**Amendment on 27 December 2026.** The maintainer approved a separate
exception for [#156](https://github.com/prague-engineering/domain-kernel/pull/156).
The [first CI run](https://github.com/prague-engineering/domain-kernel/actions/runs/52114347281)
on head `ddcb1a3e06ac295dfefe084e38abe84333a54976` failed the locked
audit and 12 of 34 Linux installation reports solely on
[GHSA-rr9w-vmjp-9cg9](https://github.com/advisories/GHSA-rr9w-vmjp-9cg9).
The [reviewed OSV record](https://osv.dev/vulnerability/GHSA-rr9w-vmjp-9cg9)
listed no fix. [PyPI](https://pypi.org/project/pillow/) still listed
Pillow 13.0.0 as the latest release. This allows verification with controlled
inputs to proceed while the risk of a process crash in ImageMath remains.

The [locked audit](../../development/audit_locked.sh) accepts this finding
only for SDK 0.1.0a1 on the same-repository `dk1-003-data-handling` PR #156
against `main` at `4f9f2a68e95e4ee3d5b49d67107bd8e3c6b84d6a` and the
first CI run of its confirmed merge from that base. Local audits, other PRs,
tags, schedules, manual runs and subsequent main runs stay strict.
The [installation check](../../development/consumer_install/pillow.py)
requires the audit output and the same GitHub revision. Only transitive
Pillow 13.0.0 in `documents`, `documents-specialty`,
`documents+documents-specialty`, `documents+documents-media`,
`documents+inference` and `combined` qualifies.

Keep the finding visible, the seven-day cooldown intact and all other
findings blocking. The approval ends on a new release, a changed advisory,
missing evidence or 7 January 2027 at 00:00 UTC, whichever comes first.
Remove the exception and repeat both audits when ordinary enforcement
resumes. The [scope tests](../../tests/unit/tooling/test_pillow_exception.py)
cover the approval and refusal paths. This amendment leaves the historical
verdicts below unchanged and grants no merge or release approval.

## Candidate and procedure

The worktree identity returned by [revision()](../../development/consumer_install/report.py)
before adding this evidence file was

```text
4f9f2a68e95e4ee3d5b49d67107bd8e3c6b84d6a+bcddcad2e40fb050c9906114a52a3538176c9cbe5973be006d54a7c137e24c78
```

The digest includes all modified and untracked non-ignored candidate files.
Reproduce on an unstaged checkout against that base, excluding this record.
The final review must refer to the exact submitted revision. Earlier and
later runs must not be pooled to credit a missing control.

| Artifact | SHA-256 |
|---|---|
| domain_kernel-0.1.0a1-py3-none-any.whl | `f25811612e6ce1cf6b48816b04ec4872ee5dd76b0aa36b9e20668323c6dc7ace` |
| domain_kernel-0.1.0a1.tar.gz | `2394101be9fda3a21d73dfbde12ddda394a6aa8f23d62bb1b4853a3965bab788` |

macOS 27.3.1 arm64, uv 0.13.7, CPython 3.13.12 and 3.14.3.
SQLite and a disposable PostgreSQL 18.6 cluster on a private Unix socket
were used for the integration tests. Only synthetic data was supplied.
Use an empty scratch location, supply `DK_TEST_POSTGRES_DSN` for a disposable
database and provision the approved vocabulary in advance. The commands
below use one environment per interpreter and omit log redirection.

```sh
out=local/dk1-003
uv sync --locked --group notebook --extra ontology --extra s3 --extra sharepoint \
  --extra documents --extra inference --extra discovery-workflow --extra matching \
  --extra linkml --extra postgres
uv lock --check --offline
uv run --locked --no-sync ruff check .
uv run --locked --no-sync ruff format --check .
uv run --locked --no-sync basedpyright
uv run --locked --no-sync pytest -q --tb=short tests/unit -m 'not notebook' \
  --junitxml="$out/witness-unit.xml"
uv run --locked --no-sync pytest -q --tb=short tests/integration/discovery \
  --junitxml="$out/witness-discovery.xml"
uv run --locked --no-sync pytest -q --tb=short tests/integration \
  --ignore=tests/integration/discovery -m 'not notebook' --junitxml="$out/witness-integration.xml"
uv run --locked --no-sync pytest -q --tb=short tests/integration/tooling/notebook \
  -m notebook --junitxml="$out/witness-notebook.xml"
uv run --locked --no-sync python -m development.consumer_install.controls \
  --junit "$out/witness-unit.xml" "$out/witness-discovery.xml" "$out/witness-integration.xml" \
  --output "$out/witness-controls/313"
UV_PROJECT_ENVIRONMENT="$PWD/$out/python314" uv run --python 3.14 --locked --extra ontology \
  pytest -q --tb=short tests/unit tests/integration/tooling/test_independent_install.py \
  -m 'not notebook' --junitxml="$out/witness314.xml"
UV_PROJECT_ENVIRONMENT="$PWD/$out/python314" uv run --locked --no-sync --python 3.14 \
  python -m development.consumer_install.controls --junit "$out/witness314.xml" \
  --output "$out/witness-controls/314"
uv build --no-sources --out-dir "$out/wheel2"
for version in 3.13 3.14
do
  uv run --locked --no-sync python -m development.package_checks --python "$version" \
    --wheel "$out"/wheel2/*.whl --source "$out"/wheel2/*.tar.gz --core-only
done
```

| Observation | Result |
|---|---|
| Python 3.13 unit, discovery, remaining integration and notebook shards | 1,141 + 436 + 684 + 6 = 2,267 passed, 11 skipped, no failures. |
| Python 3.14 units with ontology and the loopback installation controls | 1,150 passed. This is a subset of the entire SDK suite. |
| Both [control catalogs][controls] | 152 mandatory controls passed on each interpreter. Both reports matched the worktree identity and the exact reviewed IDs. |
| [Distribution contents](../../development/consumer_install/matrix.py) | Both archives matched the SDK files and dependency metadata including all eleven extras. The combined selection collected exactly the 153 distinct expected IDs. |
| [Installed core profiles][package] | Wheel and sdist on both Pythons each verified 571 exports, typed positive consumers, rejection of 32 and six invalid calls in their respective groups and cold imports. |
| Installed freight fixture | Two cases passed with documents and inference enabled, external IP connections denied and a real loopback server. |
| Source quality | Ruff lint and format, BasedPyright, lock consistency, YAML and TOML parsing, `git diff --check` and the installed Prettier binary on package.json passed. The local pnpm shim failed before invoking Prettier. |

The eleven exclusions on Python 3.13 are one missing pair of manufacturing
inputs, one missing offline OCR and layout profile, four missing development
ROBOT checks and five PostgreSQL-only variants on SQLite. The paired
PostgreSQL variants ran. The main integration shard excludes the six
notebook cases run separately. No release qualification follows from these
results. The local reports are ignored. They can contain private paths and
machine details.

## Storage observations

Use [the controlled freight scenario][journey] and the [journal tests][storage].
Before running, distinguish the following expected copies. The marker names
below are fixture descriptions. They contain no customer information.

| Marker | Permitted location and observation |
|---|---|
| Original-only HTML comment | Only the supplied input. Absent from managed files, prompt and logs. A separate [archive control][originals] produced a real stored original and then removed it. |
| Freight text | In the upstream file and the permitted receiver body. Absent from managed files in the default journey. The separate excerpt control reopened the saved text without its upstream file. |
| Guidance, credentials and request | The disallowed guidance was refused before registration. A synthetic key could reach the approved HTTP authentication header only. Request framing appeared in the receiver. A separate request marker appeared in journal bytes only on its own opt-in. |
| Response | A raw JSON spacing marker was present in the authorized response column and absent after removal. The definition survived in the workspace. An exact replay raised an unavailable result without another delivery. |
| Execution | SQL retained digests with empty body columns. Normal INFO output, inspected report, refusal, history and draft were checked independently of the public inventory. |
| Reference material | Four distinct local markers were authorized separately, as described below. No raw fields appeared in the private non-retaining journals. |
| Cache, export and backup | Scanned all fixture workspace files except the upstream source. Also checked a real serialized publication and two explicit SQLite backup copies. Host caches outside the isolated workspace are outside the observation. |

For a separate export and backup control, use [the proposal fixture][removal]
with its synthetic generator, once with reply capture off and once on. Mark
the unapproved proposal meaning, raw response whitespace, manually approved
quotation and acceptance reason independently. Publish version 1.0.0, write
`serialize()` to a host file, and use `sqlite3.Connection.backup` on both
databases. Scan literal and hexadecimal marker representations.

The workspace backup held the draft meaning, approved quotation and reason.
The journal backup held the raw marker and meaning only with opt-in. The
first export check expected just the quotation. It correctly detected the
reason too. The [published decision summaries][bundle] and the [guide][guide]
include approved reasons. Repeating against that contract found the quotation
and reason, with no draft or raw marker. Deleting the reply left the earlier
backup byte-identical, the journal without those markers, and the publication
byte-identical. This is a concrete reason to handle external backups separately.

For [interrupted removal][removal] inject an exception immediately before and
after `Journal.remove` commits. Reopen, reuse the plan and key twice and
inspect the histories. An intact old copy was readable before its change.
After its change no replay path served it. The audit contained one STARTED
and one SUCCEEDED for the same actor with the completion linked to the intent.
The separate request was then removed. A [fresh process][restart] checked
the receipts and absent copies without providers. Original, text and excerpt
removal additionally left a citation unresolved, with its source identity intact.

The receipt covers indexed, scoped copies. Earlier unindexed journals, uncited
calls, unbound stores, shared originals, immutable publications, external
archives and database storage remnants need separate handling. Serialize
concurrent host changes to files during cleanup. Comprehensive erasure is
separate work.

## Journal matrix

Reproduce the supplemental journal check in an isolated Python 3.13 process
with the network denied and a socket connect tripwire. Exercise the
[direct gateway][journal] and the [document graph fixture][storage] with
a recording host provider. Test both a default and a separately routed
EXTRACT stage. Use the [classifier fixture][classifier] with its synthetic
completion and Decisions response in the fourth case. Change only the
provider return at the selected stage to a complete response, a
`TruncatedResponseError` with a distinct fragment or a `TimeoutError`
with a private marker. These are storage tests with synthetic delegates.
The actual managed transport is exercised separately.

- Across the four targets, three outcomes, three `retain_responses`
  settings (omitted, false, true) and two host write permissions, all 72
  combinations matched the following expectations. With conflicting opt-in
  there were no sends. Revocation by the authority with the client setting
  still enabled also prevented each of four sends. Otherwise the selected
  stage ran once. SQL showed payloads only with the flag and grant together.
  A timeout left a pending reservation without opt-in or a stored timeout
  receipt with opt-in. The fragment appeared only in authorized payloads.
  Secrets were absent from error text and journal bytes. An exact second
  call left both rows and delivery counts unchanged.
- For each target and outcome, copy only the private databases, omit
  checkpoints and drop the two new tables in the copies to reproduce the
  historical responses-only shape. Reopen with three flags, read allowed
  or denied and writes on or off. Deny new capture at the authority in
  every case. All 144 combinations preserved the complete journal bytes and
  recorded zero new deliveries. Only explicit true with a read grant returned
  the prior result or its original error.
- Set the target payload to NULL and then to a substituted byte sequence
  in each copy. All 24 reads refused without a send. Restore valid rows.
  A separately permitted new input and scope reached each of the 12 target
  delegates once. No test changed a previously stored response to make it
  count as a new request.
- Exercise scope shadow, resumable omissions and focused omission recovery
  with default aggregate discovery and proposal batching. Each refused
  construction without the opt-in and stopped before dispatch with a
  conflicting host grant. The permitted controls ran extract, coverage and
  verify. An initial probe specified incompatible evidence binding. Selecting
  the required aggregate configuration let the intended checks run.

The local supplemental procedures are in the ignored `local/dk1-003/probes`
directory. The two journal programs are `suppMatrix.py` and `histMatrix.py`.
Run each from the checkout using Python's standard input with the macOS
profile `(version 1) (allow default) (deny network*)`. Only the procedure,
results and repository-owned fixtures are included in this record.

## Transport observations

[Managed delivery tests][dispatch] used two actual loopback listeners and
recorded socket connections and HTTP bodies. Each adapter, direct and on a
replay miss, refused unapproved content, a different deployment on the same
host, scheme, port, path and address changes before a connection. Restoring
the approved selection delivered two files. A separate grant calibrated the
other listener. A redirect produced one original request and zero follow-ups.
The [property test][projection] varied port 1 through 65535 and suffixes
from a bounded alphabet using Hypothesis. It checked case folding and exact
deployment, endpoint and routing differences. These are generated samples.
A separate peer double and changed, duplicate and unreadable wire fields
were rejected by the final checks.

Supplemental checks repeated the managed adapters directly and behind the
journal with an external IP deny rule. To repeat the first, withdraw TRANSMIT
in the socket connect observer after preliminary approval. Record incomplete
headers as well as complete requests at the controlled receiver. Each of four
connections carried zero HTTP bytes. Restoring the grant and using the same
request produced one complete delivery in each case.

For the other check, compose and round-trip the [local unit reference fixture][pins]
with independent markers in the selected definition meaning, ontology
literal, applicability text and license notice. Include the pack pin and
publisher metadata in the request context. Vary one selected field at a time,
first refusing its transmission and then allowing just that field to the
exact target. Change the company routing query from `version=1` to
`version=2` before the authorized control. LiteLLM refuses queries on its
base URL. Across the four combinations there were 16 authorized field
deliveries and zero connections for denied content or changed routes.
The other three markers were absent from each delivered body. The material
was supplied explicitly. Integration with the future guided paths belongs
to #87 and released pack upgrades to #126.

For the isolated installed run, use [PackageInstaller](../../development/installed_package.py)
with the exact wheel and extras `documents` and `inference` and the dev
test group. Copy only the freight test into an empty temporary directory
outside the checkout. Use an empty home and cache, `HF_HUB_OFFLINE=1`,
`LITELLM_LOCAL_MODEL_COST_MAP=True`, isolated Python `-I` and verify the
resolved import path is inside the new virtual environment. Run
`-m pytest -q --tb=short` on that file. On macOS use `sandbox-exec -p`
with the following profile. The socket counter is independent of containment.

```text
(version 1) (allow default)
(deny network-outbound (remote ip "*:*"))
(allow network-outbound (remote ip "localhost:*"))
```

Eight additional cases under that profile covered both adapters, absent
endpoints, missing or replaced tokenizer data and a changed parser asset.
A bound but unavailable local endpoint received only the two deliberate
connection attempts. Starting the same listener permitted the next request.
There was no provider fallback. Python socket observers do not establish
a process-wide guarantee for arbitrary extension code.

## Worker and file lifetimes

The current [RDFLib subprocess][ontology] was exercised in an empty working
directory with network and writes denied. Observe the actual child by
subclassing `subprocess.Popen` and delegating to its real methods. Check
the fixed isolated interpreter invocation and empty environment. Use a valid
single Turtle statement, invalid input, a 150 ms deadline, an injected
`CancelledError` at entry to `communicate` after launch, then valid input
again. Exit codes were 0, 2, -9, -9, 0. In each case `waitpid(pid, WNOHANG)`
reported an already reaped child and the directory remained empty. An
initial 1 ms check expired before the worker started. The interruption is
an injected exception at a synchronous boundary. Actual asynchronous
cancellation is separately covered at the public model caller.

For [checkpoint replacement][owned], observe one temporary file immediately
before `Path.replace`. Inject cancellation, timeout and OS failure there
separately. Each preserved the existing pointer and left no temporary file.
A subsequent valid replacement also left none.

## Corrections during development

- Four of the sixteen public caller cases initially reproduced duplicate
  delivery when an unjournalled extraction reopened with the same operation
  key. This was a high impact defect in the candidate. A broader guard then
  blocked the separate fresh-run control on both backends. The corrected
  [extraction service](../../src/domain_kernel/discovery/application/services/extract_proposals_service.py)
  binds standalone correlation to the invocation and keeps coordinated
  run identity. [The pending guard][clockguard] excludes the attempt ordinal.
  Keep both the receiver count and the genuinely new run in future reviews.
  This finding concerns a synthetic development run. No external incident
  was observed.
- Initially a write-only checkpoint grant also required historical read
  permission when no object existed. The [regression][storage] now creates
  the first checkpoint, denies historical access and accepts a later granted
  read with no additional generation.
- The initial core import loaded SQLite eagerly. Moving the import to the
  actual database boundary restored the clean import check. A preliminary
  3.14 run without ontology failed four RDF-dependent tests. Repetition with
  the declared extra passed. A macOS path alias also required resolving
  both paths in the independent installed-origin check.

## Pending runtime observations

- **AC-03** needs an independent OS principal on the same storage. Compare
  an owner-only journal with a deliberately readable synthetic control
  under that other principal. Require denial by the SDK before a sensitive
  write, restore private ownership and permissions, and replay the authorized
  control. Mode-bit tests alone cannot substitute for this. Use a
  controlled filesystem and synthetic data.
- **AC-10** still needs the applicable security checks and hosted matrix.
  Local package metadata and controlled installer tests do not qualify the
  34 independent Linux profiles. Do not extend #75's time-limited dependency
  disposition to a new change without review. The verified transport depends
  on the tested HTTP and provider libraries exposing the checked handoff.
  Recheck those hooks on every supported version change.
- Real OwlStruct exchange awaits #120. The [worker profile][worker] specifies
  the decisions that can be inspected now. For #123 and repetition in #99
  verify both supported platforms and both Pythons, pinned SABRINA selection,
  approved imports and contexts, absent assets, decoy executables and
  plugins, ambient secrets, network and process attempts, sanitation, limits
  at equality and one over, independent disabling, child cleanup and retained
  files on all exits. There is no worker binary measurement in this record.
- #84 must consume the structural attribution and record outcomes without
  restoring raw retention. #85 owns authorization to repeat an uncertain
  effect and coordinated deadline migration. #95 must repeat the local-asset
  checks with its complete parser profiles. #99 repeats integrated coverage.
- Independent engineering review and acceptance of the exact change for
  storage, transmission and offline refusal are **NOT_RUN**. This is the
  implementer's evidence. A maintainer owns merge and release decisions.

## Bounded replay model

For REQ-03.8 and REQ-08.9 the design invariant is at most one release of a
single journal key. The observer counts at the irreversible transport step.
[Reservation and refusal][journal] map to an atomic SQLite reservation and
the removal of a proven unused reservation. [Send][peer] maps to the
checked HTTP release. Loss covers both a pending entry after interruption
and an unresolved receipt. [Remove][capture] is the atomic column change.
A fingerprint-only result has the same no-send rule as a removed result.

The model has one key, one successful reservation owner at a time, repeat
attempts, one body and at most two deliveries. Two suffice to exhibit a
violation. Competing callers that cannot reserve have no observable effect.
The abstraction assumes shared, durable atomic storage, honest before-send
classification, one delivery per release and no external deletion of the
database. It excludes direct delivery without a journal, identity derivation,
database corruption, provider behavior and progress guarantees. It establishes
a property of this finite model only. The receiver and restart cases check
the correspondence separately.

With the repository-pinned TLA+ Tools 1.7.4 JAR, Java 25.0.2 and TLC 2.19,
run `java -cp "$jar" tlc2.TLC -workers 1 -config intact.cfg JournalRelease`
with the two files below in an empty scratch location. Breadth-first
exploration found 14 distinct states, 27 generated, none left on the queue.
Deadlock checking was enabled with terminal stuttering. No state constraints,
symmetry, fairness or search-depth restrictions were added.

Enabling `RetryUnknown` alone produced Reserve, Send, LoseOwner, Reserve,
Send. Enabling `ReplaceMissing` alone produced Reserve, Send, Reply without
body, Reserve, Send. Both violated `Once`. With both constants false, adding
`INVARIANT NoCorrection` and `INVARIANT NoLoss` separately produced witnesses
for a refusal followed by an approved retained reply and a lost outcome.
Repeating the intact configuration produced the same counts and no violation.

```tla
------------------------- MODULE JournalRelease -------------------------
EXTENDS Naturals
CONSTANT RetryUnknown, ReplaceMissing
VARIABLES row, active, delivered, corrected
vars == <<row, active, delivered, corrected>>
Init == /\ row = "absent" /\ active = "idle"
        /\ delivered = 0 /\ corrected = FALSE

Reserve ==
    /\ active = "idle"
    /\ row = "absent" \/ (RetryUnknown /\ row = "uncertain")
                       \/ (ReplaceMissing /\ row = "fingerprint")
    /\ row' = "reserved" /\ active' = "ready"
    /\ UNCHANGED <<delivered, corrected>>

Refuse ==
    /\ active = "ready"
    /\ active' = "idle" /\ row' = "absent" /\ corrected' = TRUE
    /\ UNCHANGED delivered

Send ==
    /\ active = "ready" /\ delivered < 2
    /\ active' = "sent" /\ delivered' = delivered + 1
    /\ UNCHANGED <<row, corrected>>

LoseOwner ==
    /\ active \in {"ready", "sent"}
    /\ active' = "idle" /\ row' = "uncertain"
    /\ UNCHANGED <<delivered, corrected>>

Reply ==
    /\ active = "sent"
    /\ active' = "idle" /\ row' \in {"retained", "fingerprint"}
    /\ UNCHANGED <<delivered, corrected>>

Remove ==
    /\ row = "retained" /\ row' = "fingerprint"
    /\ UNCHANGED <<active, delivered, corrected>>

Next == Reserve \/ Refuse \/ Send \/ LoseOwner \/ Reply \/ Remove
        \/ (active = "idle" /\ UNCHANGED vars)
Once == delivered <= 1
NoCorrection == ~(corrected /\ row = "retained")
NoLoss == ~(delivered = 1 /\ row = "uncertain")
=========================================================================
```

```text
INIT Init
NEXT Next
INVARIANT Once
CONSTANT RetryUnknown = FALSE
CONSTANT ReplaceMissing = FALSE
```

Ran the existing [lease](../../tests/formal/discovery_lease/check.sh) and
[evidence reader](../../tests/formal/evidence_reader/check.sh) scripts with
the same pinned local JAR and local Java listener. Their intact models
exhausted 11 and 5,856 distinct states respectively. Both scripts detected
their deliberate broken variants. The lease script suppresses terminal
deadlock checks in its existing config. Neither model proves the Python SDK.

## Acceptance

AC results describe only the recorded scope. A mandatory check left open
prevents completion even if the corresponding behavior has local evidence.

| Criterion | Result | Observation | Evidence |
|---|---|---|---|
| AC-01 | PASSED | Detached settings and route checks, offline limit enumeration, both supported interpreters, review calls and timed compact handoffs agreed. | [projection][projection], [types][types], [pages][pages], [clocks][clocks] |
| AC-02 | PASSED | Compared distinct original, evidence, definition, request, reply, quotation, review, credential and reference markers across the controlled runs. SQL, managed files, INFO, publication and synthetic host snapshots matched their disclosed scopes. | [journey][journey], [storage][storage], [marker][marker], [withdraw][withdraw] |
| AC-03 | BLOCKED | Default, routed, classifier and direct journal checks passed, including truncated and timed-out calls and historical permissions. The independent filesystem check by a second principal remains open. | [storage][storage], [classifier][classifier], [matrix][matrix], [owner][owner] |
| AC-04 | PASSED | Compared read availability, independently retained evidence, one linked removal, source identity, review attribution and published bytes. Checked interruption before and after the journal change, reopening and repeated calls. | [removal][removal], [originals][originals], [restart][restart] |
| AC-05 | PASSED | Exercised two listeners, direct and wrapped routes, authority reversal, redirects, separate reference fields, routing query changes, exact-body and peer controls. No data reached an unauthorized recipient. | [dispatch][dispatch], [projection][projection], [withdraw][withdraw] |
| AC-06 | PASSED | The applicable installed local path ran under external IP denial with a loopback recipient and connection observer. Future worker observations are excluded below. | [journey][journey], [withdraw][withdraw], [worker][worker] |
| AC-07 | PASSED | Missing or substituted assets and absent endpoint were refused. Repeating before correction did not enable a fallback. Peer and destination controls also refused. | [assets][assets], [dispatch][dispatch] |
| AC-08 | PASSED | Before-send correction, confirmed receipt followed by connection loss or cancellation, reopening, the no-repeat matrix, restored local processing and owned cleanup were checked separately. | [dispatch][dispatch], [storage][storage], [exits][exits] |
| AC-09 | PASSED | Compared guide, composition and managed transport with a core install and the controlled journey. The host owns extension isolation, backup lifecycle and downstream retention. | [guide][guide], [custom][custom], [cold][cold] |
| AC-10 | NOT_RUN | The local regression results and both interpreter control exports are above. Full hosted installation and applicable security checks and independent acceptance remain open. | [controls][controls], [offline][offline], [package][package] |

## Requirement observations

Each leaf has a separate local result. Evidence links identify a test, a
contract inspected directly or a supplemental procedure in this record.
The mappings for each group include every AC that names that group.
The local observations cover 132 PASSED and 1 BLOCKED. The 14 marked
NOT_APPLICABLE require future integrations. Their expected controls are
documented and their runtime observations remain pending.

### REQ-01 · Inspection and effective limits

Mapped to AC-01, AC-10.

| Obligation | Result | Observation | Evidence |
|---|---|---|---|
| REQ-01.1.1 | PASSED | All 20 categories appeared before processing. Policy presets kept sensitive captures off by default. | [snapshot][snapshot], [projection][projection] |
| REQ-01.1.2 | PASSED | Managed destinations have logical labels. Host storage and external copies are identified separately. | [snapshot][snapshot], [guide][guide] |
| REQ-01.2.1 | PASSED | The client selected the configured adapter and reported its intended route separately from its policy. | [gateway][gateway], [dispatch][dispatch] |
| REQ-01.2.2 | PASSED | Both adapters reported their configured target prior to a connection. | [dispatch][dispatch] |
| REQ-01.2.3 | PASSED | Inspected policy and route separately. One can name a gateway with no permitted recipients. | [projection][projection], [snapshot][snapshot] |
| REQ-01.2.4 | PASSED | Observed an empty destination tuple and an explicit singleton under separate configurations. | [projection][projection], [journey][journey] |
| REQ-01.3 | PASSED | An injected hybrid parser named Docling and its vocabulary without reading the supplied path. | [projection][projection], [assets][assets] |
| REQ-01.4.1 | PASSED | The synthetic key and private filename were absent from the report representation. | [journey][journey], [projection][projection] |
| REQ-01.4.2 | PASSED | No source was supplied to inspection. The reported parser and gateway facts contained no input body. | [projection][projection], [journey][journey] |
| REQ-01.5 | PASSED | The receiver and connect observer were empty at inspection. | [journey][journey] |
| REQ-01.6 | PASSED | The guide identifies workspace compatibility, permissions, retained rows and verification as access-dependent. | [guide][guide] |
| REQ-01.7 | PASSED | The guide distinguishes actual peer, TLS, credentials and service behavior from offline facts. | [guide][guide] |
| REQ-01.8 | PASSED | Enumerated numeric configuration declarations separately. Installed typed consumers exercised the limit API. | [projection][projection], [types][types] |
| REQ-01.9 | PASSED | For each tested client setting the text included the supplied number, unit, stable path and next action. | [projection][projection], [limits][limits] |
| REQ-01.10 | PASSED | Omitted, equal and changed values in Python and TOML produced distinct origins. A lower gateway limit controlled the bound. | [projection][projection] |
| REQ-01.11 | PASSED | Both controlling paths were reported at a tie. | [projection][projection] |
| REQ-01.12 | PASSED | Read action and explanation together. Upper bounds refer callers to the host before raising SDK ceilings. | [limits][limits], [projection][projection] |
| REQ-01.13 | PASSED | Observed an unknown host, an independently disabled bound and inapplicable stage and run clocks. | [projection][projection] |
| REQ-01.14 | PASSED | Replaced the TOML after construction. File-open, database and DNS traps stayed silent. | [projection][projection] |
| REQ-01.15 | PASSED | Bound page and iterator sizes matched retrieval, including defaults. Both mismatched keywords and a foreign function were rejected. | [overrides][overrides], [projection][projection], [pages][pages] |
| REQ-01.16 | PASSED | Standalone 950, compact budget 950 and handoffs capped at 600 then 350 seconds. A new consolidation in the same run started with 600 available again. | [clocks][clocks], [policy][policy] |

### REQ-02 · Copies and disclosure

Mapped to AC-01, AC-02, AC-09, AC-10.

| Obligation | Result | Observation | Evidence |
|---|---|---|---|
| REQ-02.1.1 | PASSED | Document modes produced separate original-store choices. Explicit copy was refused under confidential retention. | [snapshot][snapshot], [originals][originals] |
| REQ-02.1.2 | PASSED | Extracted text has its own workspace switch and removal target. | [snapshot][snapshot], [originals][originals] |
| REQ-02.1.3 | PASSED | Evidence identity outlived removal of the raw model output. | [snapshot][snapshot], [removal][removal] |
| REQ-02.1.4 | PASSED | Stored excerpts are a separate workspace category and removal option. | [snapshot][snapshot], [originals][originals] |
| REQ-02.1.5 | PASSED | The approved statement excerpt remained readable after response removal. | [snapshot][snapshot], [removal][removal] |
| REQ-02.1.6 | PASSED | The generated meaning was present in the SQL dump while the original file marker was absent. | [snapshot][snapshot], [journey][journey] |
| REQ-02.1.7 | PASSED | Review history and the approved decision were unchanged. | [snapshot][snapshot], [removal][removal] |
| REQ-02.1.8 | PASSED | Only configurations enabling request capture stored the source marker in the journal. | [snapshot][snapshot], [storage][storage] |
| REQ-02.1.9 | PASSED | Only configurations enabling reply capture stored the reply marker. | [snapshot][snapshot], [storage][storage] |
| REQ-02.1.10 | PASSED | The inventory named the host log sink. The observed INFO log lacked the fixture markers. | [snapshot][snapshot], [journey][journey] |
| REQ-02.1.11 | PASSED | The report identifies integration caches. Host cache contents require separate inspection. | [snapshot][snapshot], [guide][guide] |
| REQ-02.1.12 | PASSED | The published bundle contained the approved quotation and review reason. Neither raw reply nor unapproved draft marker was in the export. | [marker][marker], [bundle][bundle] |
| REQ-02.1.13 | PASSED | Classified backup ownership separately. A prior host copy retained exactly the pre-removal journal content. | [marker][marker], [guide][guide] |
| REQ-02.2.1 | PASSED | Selected reference definitions have a distinct category and possible derived destinations. | [snapshot][snapshot], [withdraw][withdraw] |
| REQ-02.2.2 | PASSED | Ontology material is explicitly enumerated among retained derived inputs. | [snapshot][snapshot], [withdraw][withdraw] |
| REQ-02.2.3 | PASSED | Pack documentation appears independently of selected definitions. | [snapshot][snapshot], [withdraw][withdraw] |
| REQ-02.2.4 | PASSED | Notices have a separate entry independent of the catalog entry. | [snapshot][snapshot], [withdraw][withdraw] |
| REQ-02.3 | PASSED | Each record identifies separate transfer authorization. Sending required both process and transmission grants. | [disclosure][disclosure], [consent][consent] |
| REQ-02.4 | PASSED | No original marker was found in the default managed files. The archive control stored a removable original. | [journey][journey], [originals][originals] |
| REQ-02.5 | PASSED | The guide identifies evidence, free text, decisions, publications and retained model-derived content that can remain. | [guide][guide] |

### REQ-03 · Sensitive capture and historical access

Mapped to AC-02, AC-03, AC-08, AC-10.

| Obligation | Result | Observation | Evidence |
|---|---|---|---|
| REQ-03.1.1 | PASSED | In the four request and response combinations, the request column followed its own switch. | [storage][storage], [journal][journal] |
| REQ-03.1.2 | PASSED | The response column followed independent opt-in. Denied new writes stopped before delegation. | [storage][storage], [journal][journal] |
| REQ-03.2 | PASSED | Fingerprints survived without raw bodies. Workspace attribution and the removal receipts survived reopening. | [storage][storage], [removal][removal] |
| REQ-03.3 | PASSED | Journal SQL, file bytes and a synthetic export confirmed the permitted locations. An earlier host backup independently retained the opted-in reply. | [journey][journey], [storage][storage], [marker][marker] |
| REQ-03.4 | PASSED | Authorized transmission produced one receipt and no stored body by default. | [journey][journey] |
| REQ-03.5 | PASSED | A fresh journal with no response flag stored no reply bytes. | [storage][storage], [matrix][matrix] |
| REQ-03.6 | PASSED | A historical responses-only database replayed offline with current read permission and new writes off. | [storage][storage], [offline][offline], [historical][historical], [matrix][matrix] |
| REQ-03.7 | PASSED | The file remained byte-identical across omitted, false and denied read attempts. | [storage][storage], [matrix][matrix] |
| REQ-03.8 | PASSED | A missing, corrupt or deleted exact reply never caused a replacement call. | [storage][storage], [removal][removal], [matrix][matrix] |
| REQ-03.9 | PASSED | Omission and false kept routed and default rows structural. Classifier storage was checked separately. | [storage][storage], [classifier][classifier], [matrix][matrix] |

### REQ-04 · Confidentiality

Mapped to AC-02, AC-03, AC-05, AC-10.

| Obligation | Result | Observation | Evidence |
|---|---|---|---|
| REQ-04.1.1 | PASSED | No tested credential, source, request or raw response marker in INFO logs, including a rejected handoff. | [journey][journey] |
| REQ-04.1.2 | PASSED | Invalid URL and damaged journal diagnostics did not include the supplied markers. | [projection][projection], [storage][storage] |
| REQ-04.1.3 | PASSED | Checked representations of the report, refusal, project history and completed draft for protected markers. Removal events contained no input or reply. | [journey][journey], [removal][removal] |
| REQ-04.1.4 | PASSED | Journal SQL and file scans detected authorized controls and no tested credentials or unauthorized raw copies. | [storage][storage], [journey][journey] |
| REQ-04.2 | BLOCKED | The owner-only control passed. This run did not have an independent second filesystem principal. | [owner][owner], [storage][storage] |
| REQ-04.3 | PASSED | Mode 0640 refused before delegation, then 0600 permitted the same write. Ownership, file identity, directory and Darwin ACL checks traced. | [owner][owner], [storage][storage] |
| REQ-04.4 | PASSED | Unsafe access caused a corrective error with zero delegate calls. Restoring private access allowed one. | [owner][owner], [storage][storage] |

### REQ-05 · Removal and recovery

Mapped to AC-04, AC-09, AC-10.

| Obligation | Result | Observation | Evidence |
|---|---|---|---|
| REQ-05.1 | PASSED | The guide describes inspecting, planning, applying, reopening and verifying all five supported payload kinds. | [guide][guide], [facade][facade] |
| REQ-05.2 | PASSED | After recovery one STARTED and one SUCCEEDED event shared actor and parent linkage. Neither event contained the statement or reply. | [audit][audit], [removal][removal] |
| REQ-05.3.1 | PASSED | A citation with all dependent copies gone raised EvidenceUnavailableError. | [originals][originals] |
| REQ-05.3.2 | PASSED | The explicit replay and journal routes both reported ReplayUnavailableError. | [removal][removal] |
| REQ-05.4 | PASSED | The fresh process checked receipts and availability. Removed replies could no longer be served. | [restart][restart], [originals][originals] |
| REQ-05.5 | PASSED | Version 1.0.0 serialized to identical bytes before and after reply removal. | [removal][removal] |
| REQ-05.6 | PASSED | The complete nonempty case history compared equal after reopening. | [removal][removal] |
| REQ-05.7 | PASSED | Reopened source and revision identifiers and the revision value compared equal. | [originals][originals] |
| REQ-05.8 | PASSED | An independently retained excerpt remained available on the original evidence identity. | [removal][removal] |
| REQ-05.9 | PASSED | Injected interruptions on either side of the journal commit. Reopened and reused the plan and key with one verified result and one provider call. | [removal][removal], [capture][capture] |

### REQ-06 · Managed dispatch

Mapped to AC-05, AC-06, AC-10.

| Obligation | Result | Observation | Evidence |
|---|---|---|---|
| REQ-06.1 | PASSED | Client configuration selected the receiver. The host grant did not select a provider. | [gateway][gateway], [journey][journey] |
| REQ-06.2 | PASSED | An empty remote destination set grants no route. Explicit destination consent alone still lacked content permission. | [consent][consent], [projection][projection] |
| REQ-06.3 | PASSED | Withdrew the grant on connect. Both adapters, directly and journalled, delivered zero HTTP bytes. Restored permission allowed exactly one request. | [peer][peer], [withdraw][withdraw] |
| REQ-06.4.1 | PASSED | Remote HTTP failed destination validation, independently of any API key. | [projection][projection], [settings][settings] |
| REQ-06.4.2 | PASSED | HTTPS user information and secret query keys failed without echoing the synthetic secret. | [projection][projection] |
| REQ-06.5 | PASSED | A 307 produced one request and no follow-up, including after reopening. | [dispatch][dispatch], [handoff][handoff] |
| REQ-06.6 | PASSED | Selected four separately marked fields from an actual local pack. Denied content never connected, and each separately approved field reached its receiver. | [consent][consent], [withdraw][withdraw] |
| REQ-06.7.1 | PASSED | The final byte-level authorization path accepts no local catalog grant as a transfer decision. | [consent][consent], [withdraw][withdraw] |
| REQ-06.7.2 | PASSED | No publisher metadata is a substitute for the current authority callback. | [consent][consent], [withdraw][withdraw] |
| REQ-06.8 | PASSED | No pack identity can independently grant PROCESS or TRANSMIT. | [consent][consent], [withdraw][withdraw] |
| REQ-06.9 | PASSED | Adapter selection travels from client configuration through explicit recursive binding, independently of permission resolution. | [gateway][gateway] |
| REQ-06.10 | PASSED | A changed selection was refused without substituting an allowed recipient. | [consent][consent], [dispatch][dispatch] |
| REQ-06.11 | PASSED | Destination policy checks no balance and issues no budget. Attempts and byte limits remain separate. | [settings][settings], [consent][consent] |
| REQ-06.12 | PASSED | Two approved files used the configured machine decision without another human prompt. | [dispatch][dispatch] |
| REQ-06.13 | PASSED | Source settings and copy overrides contain no model selection or endpoint. | [settings][settings], [sets][sets] |
| REQ-06.14 | PASSED | An opaque replay delegate was refused before its generate method could run. | [gateway][gateway], [storage][storage] |
| REQ-06.15 | PASSED | Unparseable, changed or duplicate JSON fields and inconsistent targets were refused. | [handoff][handoff], [projection][projection] |
| REQ-06.16 | PASSED | Excluded local destinations produced no observed connect call. | [consent][consent], [dispatch][dispatch] |
| REQ-06.17 | PASSED | Only the host supplies the key. It is absent from the sender inventory and inspected records. | [handoff][handoff], [journey][journey] |
| REQ-06.18 | PASSED | Both managed transports share a one-use target and a final release check immediately before HTTP headers. | [handoff][handoff], [peer][peer] |
| REQ-06.19 | PASSED | Built the outbound request from the approved canonical bytes and endpoint. The receiver observed the expected path and excerpt. | [handoff][handoff], [dispatch][dispatch] |
| REQ-06.20 | PASSED | Both client profiles disable following redirects. No second request was observed. | [handoff][handoff], [dispatch][dispatch] |
| REQ-06.21 | PASSED | Unverified delegates never received the request. Explicit host trust has separate restrictions. | [gateway][gateway], [storage][storage] |
| REQ-06.22 | PASSED | Rejected unverifiable content, including repeated JSON keys, before HTTP delivery. | [projection][projection], [handoff][handoff] |
| REQ-06.23 | PASSED | Company and LiteLLM transports exercised the same grant, negative controls and loopback observer. | [dispatch][dispatch], [handoff][handoff] |
| REQ-06.24 | PASSED | Misses through a journal exercised both delegates under the same change matrix as direct generation. | [dispatch][dispatch], [journal][journal] |
| REQ-06.25 | PASSED | Loopback has its own destination list and separate cleartext development switch. | [projection][projection], [consent][consent] |
| REQ-06.26 | PASSED | The existing keyword-only generator signature was retained. Installed host extension checks ran. | [contract][contract], [types][types] |
| REQ-06.27 | PASSED | Refused wildcard, ambiguous path, repeated query, embedded credentials and invalid port variants. | [projection][projection] |
| REQ-06.28 | PASSED | The live numeric peer was accepted. The mismatched stream control could not release headers. | [projection][projection], [peer][peer] |
| REQ-06.29 | PASSED | A changed prepared URL was rejected. Mutations of scheme, deployment, host, port and path produced no connections. | [projection][projection], [dispatch][dispatch] |
| REQ-06.30 | PASSED | A changed notice invalidated the prepared pair. The approved request was the only one delivered. | [projection][projection], [dispatch][dispatch] |

### REQ-07 · Local processing

Mapped to AC-06, AC-07, AC-09, AC-10.

| Obligation | Result | Observation | Evidence |
|---|---|---|---|
| REQ-07.1.1 | PASSED | An installed wheel processed a local HTML contract with the documents extra under denied external IP egress. | [journey][journey], [assets][assets] |
| REQ-07.1.2 | PASSED | The approved numeric loopback route succeeded. Changes produced zero connection attempts. | [dispatch][dispatch], [consent][consent] |
| REQ-07.2 | PASSED | The offline fixture connected only to the selected socket. No other adapter was called on failure. | [journey][journey], [dispatch][dispatch] |
| REQ-07.3 | PASSED | Missing and replaced vocabulary files failed locally. Hybrid processing uses verified bytes without a cache downloader. | [assets][assets], [tokenizer][tokenizer] |
| REQ-07.4.1 | NOT_APPLICABLE | OwlStruct import is pending #120. Approved local-only input rule recorded for integration. | [worker][worker] |
| REQ-07.4.2 | NOT_APPLICABLE | OwlStruct export is pending #120. The same approved-input rule applies. | [worker][worker] |
| REQ-07.4.3 | NOT_APPLICABLE | The private worker is absent. #123 must observe selection from a pinned local import closure. | [worker][worker] |
| REQ-07.4.4 | NOT_APPLICABLE | The private worker is absent. #123 must observe resolution of exact local contexts. | [worker][worker] |
| REQ-07.4.5 | NOT_APPLICABLE | No private executable was launched. Selection of the pinned SABRINA executable requires #123. | [worker][worker] |
| REQ-07.5 | PASSED | Inspected the existing RDFLib loader and exercised supplied closures and contexts. No model handoff is in that path. | [ontology][ontology], [imports][imports] |
| REQ-07.6 | NOT_APPLICABLE | The future worker must ignore ambient credentials. #123 and #99 own the real observation. | [worker][worker] |
| REQ-07.7 | NOT_APPLICABLE | Pinned executable override rejection awaits #123. | [worker][worker] |
| REQ-07.8 | NOT_APPLICABLE | Plugin exclusion under the private worker awaits #123. | [worker][worker] |
| REQ-07.9 | NOT_APPLICABLE | Private worker import path isolation awaits #123. | [worker][worker] |
| REQ-07.10 | NOT_APPLICABLE | ROBOT decoy non-execution awaits #123. No fallback is provided in this change. | [worker][worker] |
| REQ-07.11 | NOT_APPLICABLE | OWLAPI decoy non-execution awaits #123. It remains a development reference. | [worker][worker] |
| REQ-07.12 | NOT_APPLICABLE | Synthetic ceiling decisions were exercised. Aggregate worker output bytes at and above the limit require #123. | [worker][worker], [projection][projection] |
| REQ-07.13 | NOT_APPLICABLE | Sanitizing the private worker's actual output requires #123. | [worker][worker] |
| REQ-07.14 | PASSED | Current RDFLib tests exercised explicitly supplied imports and JSON-LD context bytes. The SDK supplies a local closure. | [imports][imports], [ontology][ontology] |
| REQ-07.15 | NOT_APPLICABLE | Synthetic time and host limits were evaluated. Measuring the private worker deadline requires #123. The current RDFLib loader retains its own timeout. | [worker][worker], [projection][projection] |

### REQ-08 · Failure, cancellation and repeated work

Mapped to AC-06, AC-07, AC-08, AC-10.

| Obligation | Result | Observation | Evidence |
|---|---|---|---|
| REQ-08.1.1 | PASSED | Removed a required local parser asset and the hybrid vocabulary. Processing stopped with a provisioning diagnostic. | [assets][assets] |
| REQ-08.1.2 | PASSED | Substituted local bytes failed verification at use. The original verified bytes restored operation. | [assets][assets] |
| REQ-08.1.3 | PASSED | An unverifiable local peer and an opaque delegate both stopped before protected handoff. | [projection][projection], [storage][storage] |
| REQ-08.1.4 | PASSED | An unapproved deployment and a second local address failed before connection. | [dispatch][dispatch] |
| REQ-08.2.1 | PASSED | Secret URL components and malformed stored content were absent from the observed refusal text. | [projection][projection], [storage][storage] |
| REQ-08.2.2 | PASSED | Asset and private journal errors identified local provisioning or access correction. | [assets][assets], [owner][owner] |
| REQ-08.3 | PASSED | A changed grant or corrected file permissions enabled the originally refused work. | [storage][storage], [journey][journey] |
| REQ-08.4 | PASSED | Callers observed CancelledError on interrupted managed and journalled work. | [dispatch][dispatch], [storage][storage] |
| REQ-08.5 | PASSED | A real worker ran with writes denied. Checkpoint replacement exposed one temporary file then none on success, error, timeout and injected cancellation. | [owned][owned], [exits][exits] |
| REQ-08.6 | PASSED | Observed and checked each real RDFLib child after exit on five paths. The current worker spawns no subprocesses of its own. #123 needs its own tree measurements. | [ontology][ontology], [exits][exits] |
| REQ-08.7 | PASSED | Two failed connections per adapter reached only the selected local address. Starting that listener enabled one successful request. | [dispatch][dispatch], [assets][assets] |
| REQ-08.8 | PASSED | Reopened earlier source, evidence, decision and publication records after interrupted operations. | [removal][removal], [originals][originals] |
| REQ-08.9 | PASSED | A receiver recorded exactly one handoff across disconnect or cancellation and reopen. Tested direct, journal, extraction and compact paths and caller attempts 1 and 3. | [dispatch][dispatch], [storage][storage], [clockguard][clockguard] |

### REQ-09 · Ownership and compatibility

Mapped to AC-09, AC-10.

| Obligation | Result | Observation | Evidence |
|---|---|---|---|
| REQ-09.1.1 | PASSED | The guide names the SDK checks for capture, authorization, read, removal, local assets and replay. | [guide][guide] |
| REQ-09.1.2 | PASSED | LiteLLM, managed HTTP, explicit host implementations, local readers and historical journals have separate limitations. | [guide][guide] |
| REQ-09.1.3 | PASSED | The guide requires host isolation, protected assets and bounded resources for untrusted parsing. | [guide][guide] |
| REQ-09.1.4 | PASSED | Extension credentials, network policy and subsequent behavior belong to the embedding application. | [guide][guide], [custom][custom] |
| REQ-09.1.5 | PASSED | Provider-side retention is independent of the local request and response switches. | [guide][guide] |
| REQ-09.1.6 | PASSED | Backup owners must handle expiry, replicas, restoration and removal. | [guide][guide] |
| REQ-09.2 | PASSED | Host code receives explicit trust. The guide disclaims in-process containment. | [guide][guide], [custom][custom] |
| REQ-09.3 | PASSED | The guide limits the receipt to managed logical availability and names external residual copies. | [guide][guide] |
| REQ-09.4 | PASSED | Core wheel and sdist probes observed no eager optional provider or database imports on both interpreters. | [package][package], [cold][cold] |
| REQ-09.5 | PASSED | Changes reuse ClientConfiguration, client integrations, source runtime, existing gateways and journals. | [gateway][gateway], [settings][settings] |
| REQ-09.6 | PASSED | Workspace intent commits with local changes. Journal changes commit independently. Reopened interrupted tests ran on SQLite and PostgreSQL. | [audit][audit], [removal][removal] |
| REQ-09.7 | PASSED | The existing replay identity and checkpoint protections remained in place. Offline recovery and changed-request controls were exercised. | [offline][offline], [identity][identity], [controls][controls] |
| REQ-09.8 | PASSED | The guide states both platforms, interpreters, seven default limits, metrics and host precedence. Only synthetic decisions are credited. | [worker][worker], [projection][projection] |
| REQ-09.9 | PASSED | The pending runtime section below lists #120, #123 and #99 observations. | [worker][worker], [extra][extra] |

[settings]: ../../src/domain_kernel/configuration.py
[snapshot]: ../../src/domain_kernel/_inspection.py
[limits]: ../../src/domain_kernel/limits.py
[overrides]: ../../src/domain_kernel/operation_limits.py
[projection]: ../../tests/unit/sdk/test_data_policy.py
[clocks]: ../../tests/integration/discovery/test_schema_discovery.py
[guide]: ../../docs/architecture/data-handling.md
[journey]: ../../tests/integration/discovery/test_freight_data_handling.py
[disclosure]: ../../src/domain_kernel/data_handling.py
[originals]: ../../tests/integration/sources/test_exact_capture_access.py
[storage]: ../../tests/unit/discovery/infrastructure/test_journal_policy.py
[journal]: ../../src/domain_kernel/discovery/infrastructure/local_replay_gateway.py
[owner]: ../../src/domain_kernel/discovery/infrastructure/replay/private_database.py
[restart]: ../../tests/support/removal_restart.py
[removal]: ../../tests/integration/discovery/test_proposal_extraction.py
[audit]: ../../src/domain_kernel/_removal.py
[capture]: ../../src/domain_kernel/_journal_payloads.py
[classifier]: ../../tests/integration/discovery/test_discovery_decisions.py
[dispatch]: ../../tests/integration/discovery/test_managed_delivery.py
[handoff]: ../../src/domain_kernel/discovery/infrastructure/http_handoff.py
[peer]: ../../src/domain_kernel/discovery/infrastructure/managed_transport.py
[consent]: ../../src/domain_kernel/discovery/infrastructure/inference_access.py
[gateway]: ../../src/domain_kernel/_gateway_binding.py
[custom]: ../../src/domain_kernel/discovery/infrastructure/host_managed_gateway.py
[identity]: ../../src/domain_kernel/discovery/infrastructure/replay/request_identity.py
[worker]: ../../docs/architecture/data-handling.md#reserved-profile-for-the-optional-reasoning-worker
[ontology]: ../../src/domain_kernel/modeling/infrastructure/rdflib_adapter.py
[imports]: ../../tests/integration/modeling/interchange/test_ontology_loading.py
[assets]: ../../tests/integration/sources/test_docling_sources.py
[tokenizer]: ../../src/domain_kernel/sources/infrastructure/local_tokenizer.py
[package]: ../../development/package_checks.py
[cold]: ../../development/public_api/isolation.py
[offline]: ../../tests/integration/discovery/infrastructure/test_offline_recovery.py
[clockguard]: ../../src/domain_kernel/discovery/infrastructure/replay/effect_guard.py
[facade]: ../../src/domain_kernel/project.py
[contract]: ../../src/domain_kernel/discovery/application/protocols/model_gateway.py
[types]: ../../development/public_api/consumers/setup.py
[sets]: ../../src/domain_kernel/sources/application/service.py
[policy]: ../../src/domain_kernel/discovery/domain/policies/schema_discovery_policy.py
[controls]: ../../development/consumer_install/scenarios.toml
[pages]: ../../tests/integration/review/test_scoped_review.py
[historical]: ../../src/domain_kernel/discovery/infrastructure/checkpoint/stage_checkpoints.py
[owned]: ../../src/domain_kernel/discovery/infrastructure/checkpoints.py
[exits]: #worker-and-file-lifetimes
[withdraw]: #transport-observations
[marker]: #storage-observations
[pins]: ../../tests/integration/modeling/interchange/test_ontology_loading.py
[bundle]: ../../src/domain_kernel/modeling/domain/portable/bundle.py
[extra]: #pending-runtime-observations
[matrix]: #journal-matrix
