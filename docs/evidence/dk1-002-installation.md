# DK1-002 installation and recovery verification

**Status on 2026-12-27 — BLOCKED on hosted verification and acceptance.**
The local Linux matrix and independent reader exercise passed. The
[issue](https://github.com/prague-engineering/domain-kernel/issues/75)
requires hosted checks and a separate acceptance record on the implementation
PR. Integration and closure remain pending. The raw Pillow finding remains
visible under the [approved exception](#temporary-pillow-disposition).

**Scope change on 2026-12-26.** After the second review the maintainer
required a hard cut for checkpoint identity. The published issue still
calls for successful replay of the pre-change fixture in AC-07 and its use
in AC-08. That historical compatibility check is `NOT_APPLICABLE` under the
revised direction. This record makes no claim that the earlier replay
requirement passed. The original fixture remains immutable under REQ-06.3.
Current captures exercise the positive and damaged-checkpoint cases. D1,
the retained installation and gateway names, and D2 isolation still apply.

## Temporary Pillow disposition

On 27 December 2026 the maintainer approved a separate, time-limited
exception for #75, following the [earlier exception for #151](https://github.com/prague-engineering/domain-kernel/pull/151).
Pillow 13.0.0 is a transitive dependency of optional document tooling.
[GHSA-rr9w-vmjp-9cg9](https://github.com/advisories/GHSA-rr9w-vmjp-9cg9)
describes a process crash in ImageMath integer arithmetic. The
[OSV record](https://osv.dev/vulnerability/GHSA-rr9w-vmjp-9cg9)
lists no fix and [PyPI](https://pypi.org/project/pillow/) lists 13.0.0 as
the latest release. Deferring the verification work would leave the
installation and recovery defects unchecked without an available upstream
correction. The tests use controlled inputs. The risk remains for consumers
of affected image operations. This is no assurance about untrusted files.

Keep the raw lock and per-installation findings. The maintainer accepts
this risk for this change to SDK 0.1.0a1 only. Apply REQ-03.4 and AC-03
to every other finding as written. The seven-day cooldown is unchanged.
The [locked audit](../../development/audit_locked.sh) and the
[installation policy](../../development/consumer_install/pillow.py) stop
accepting the finding on a new release, a change to the reviewed OSV record,
loss of evidence or 7 January 2027 at 00:00 UTC, whichever comes first.
Only `documents`, `documents-specialty`, `documents+documents-specialty`,
`documents+documents-media`, `documents+inference` and `combined` qualify.

The exception covers this local diff against `e4527aca`, its same-repository
`feat/dk1-002-independent-installation` PR against that exact main revision
and the first run for its confirmed merge. Other PRs, schedules, dispatches,
tags and releases stay strict. The maintainer must remove the exception
when ordinary enforcement resumes and verify the replacement through the
locked and independent audits. No release or merge is authorized here.

## Inputs

Local verification ran on 26–27 December 2026 (Europe/Prague).
The candidate was built from the working tree at
`e4527aca764e5ddef5abb3cfed083e9a5c8501f0`. The installation reports record the
additional diff digest `3e459af45c1ba6a52fd161c0389e4bfc8b878d3e97f8bbac6939db940c19a68e`.
The digest includes untracked implementation files and the preceding version
of this evidence record. The record was updated afterwards. The final pair
matched the artifacts used by the locked suite byte for byte. There is no
implementation commit or hosted run.

| Input | SHA-256 |
| --- | --- |
| `domain_kernel-0.1.0a1-py3-none-any.whl` | `d8989ddda8e87513bb3c12280607184a7f432de093a906aa97cc3ad87e94bcd0` |
| `domain_kernel-0.1.0a1.tar.gz` | `0d5daac330fe34b8e82e5de97df827f3bbfe71212fdf9101c04f8b20a8885810` |
| [Historical input](../../tests/integration/discovery/infrastructure/fixtures/completed_graph_checkpoint.json) | `8ca8f9f4589214d5bcaddb1196e40cc4fae6cc9d58e485f804877c55a950aa27` |

The 34 independent installations ran in a local Debian Bookworm arm64
container using the pinned [CI images](../../.github/workflows/ci.yml),
CPython 3.13.18 and 3.14.10, uv 0.13.7, FFmpeg and disposable PostgreSQL
18.6. System Java was absent. The SDK and locked package runs used
macOS 27.3.1 arm64, CPython 3.13.12 and 3.14.3, the same uv version and
a separate disposable PostgreSQL 18.6 cluster. Inference was scripted.
The Linux archives matched the macOS pair byte for byte.
Two builds with `SOURCE_DATE_EPOCH=0 uv build --no-sources` in separate
empty output directories matched byte for byte. Use the [release procedure](../releasing.md#verify-independent-installations)
to reproduce the locked and independent runs with the same pair. Preserve new
results separately. The following directories under ignored `local/dk75/`
contain the local evidence.

- `rc/` and `rc2/` retain the first submission. The original conclusions
  about completeness and safe recovery were incorrect. See the review below.
- `rc3/` contains the first review's ledger and reproductions. `rc4/`
  contains the second round of tests.
- `rc5/` contains the third submission. `rc6/` retains the defect
  reproductions, a superseded installation run and the stopped SDK trial.
- `rc7/` retains a second superseded installation run and the stopped SDK
  trial that exposed a replay failure in the default endpoint decision case.
- `rc8/` preserves the previous macOS results. All 34 profiles installed,
  with 12 advisory failures and 22 clean results before the exception.
  The original AC-03 and REQ-03.4 verdicts were `FAILED`.
- `rc9/` contains the first Linux results and failed controls, the
  independent reader exercise, hard-cut recovery probes and locked package
  checks. The checks of installed SDK behavior used the identical pair.
- `rc10/candidate/` contains the final pair, its independent rebuild and
  the preceding ledger as `evidence-at-installation.md`. The diff digest
  includes every implementation and test change. This record was updated
  after the runs.
- `rc10/linux/reports/<python>/<profile>/` contains the commands,
  inventories, resolver logs, registry data and scenario evidence.
  `rc10/linux/log/` contains the control reports and per-group status.
  `rc10/sdk-results.json` identifies the full SDK JUnit inputs for both
  interpreters. `rc10/linux/verify.log` and `verify.status` record the
  Linux verifier result. These are local files in the ignored evidence tree.

The Linux workflow preserves the input pair and one report directory per row
as CI artifacts. Avoid publishing raw local paths or private checkpoint data.

## Installation observations

All 34 new Linux installations passed the applicable behavior, origin,
metadata, isolation and seven-day checks. OSV returned no finding in 22.
The other 12 retain one explicitly accepted Pillow finding each. The
table gives **3.13 / 3.14** counts and the policy result for both versions.

| Row | Installed | Lock differences | Build tools | Advisory audit |
| --- | ---: | ---: | ---: | --- |
| `core-wheel` | 11 / 11 | 4 / 4 | 0 / 0 | PASSED |
| `core-sdist` | 11 / 11 | 4 / 4 | 0 / 0 | PASSED |
| `documents` | 132 / 132 | 50 / 50 | 0 / 0 | PASSED (Pillow exception) |
| `documents-specialty` | 137 / 137 | 54 / 54 | 0 / 0 | PASSED (Pillow exception) |
| `documents-media` | 52 / 52 | 22 / 22 | 1 / 1 | PASSED |
| `inference` | 65 / 65 | 28 / 28 | 0 / 0 | PASSED |
| `linkml` | 41 / 41 | 15 / 15 | 1 / 1 | PASSED |
| `matching` | 12 / 12 | 5 / 5 | 0 / 0 | PASSED |
| `ontology` | 19 / 19 | 8 / 8 | 0 / 0 | PASSED |
| `postgres` | 13 / 13 | 6 / 6 | 0 / 0 | PASSED |
| `s3` | 18 / 18 | 11 / 11 | 0 / 0 | PASSED |
| `sharepoint` | 17 / 17 | 6 / 6 | 0 / 0 | PASSED |
| `discovery-workflow` | 11 / 11 | 4 / 4 | 0 / 0 | PASSED |
| `documents+documents-specialty` | 138 / 138 | 54 / 54 | 0 / 0 | PASSED (Pillow exception) |
| `documents+documents-media` | 136 / 136 | 50 / 50 | 1 / 1 | PASSED (Pillow exception) |
| `documents+inference` | 154 / 154 | 58 / 58 | 0 / 0 | PASSED (Pillow exception) |
| `combined` | 186 / 186 | 70 / 70 | 1 / 1 | PASSED (Pillow exception) |

The count of installed distributions includes the SDK. Changes include additions,
removals and version differences relative to the selected lock subset. A different
set of versions is expected. For example, independently resolved core selected
Pydantic 2.14.4 and SQLAlchemy 2.1.10 where the lock selected 2.14.3 and 2.1.8.
The sdist used uv's built-in backend. Separately installed build tools such as
setuptools appear in `build.json`, outside the runtime count. Every row
used its own cache. The two combined runs each built `pytest-logging` and
`openai-whisper` separately. Both builds required setuptools 84.2.1.
The inventory counts distinct versions within a row. The resolver log
retains each build phase and a separate inventory of the observed build
environments. On each interpreter the paired media and combined profiles
decoded 16,000 samples from a real WAV with FFmpeg and Whisper, then
reopened evidence for the scripted transcription. Missing FFmpeg and
missing weights produced separate configuration errors. No model weights
or live provider access were needed.

The inspection of 524 referenced files matched every SHA-256. The recorded
upload times passed a second age check for 252 direct, 2,020 transitive
and eight distinct per-row build selections. All ten observed build phases
were tested separately. Removing one summary at a time caused ten rejections.
Removing each complete requirements block was also rejected. Every original
log passed again. See `rc10/age-and-phase-controls.log`.

`uv audit --locked` found one unresolved [Pillow advisory](https://github.com/advisories/GHSA-rr9w-vmjp-9cg9)
in 281 packages. The advisory lists all versions through 13.0.0 as affected
and no patched version. The affected independent resolutions also include
Pillow 13.0.0. The scoped audit passed with the temporary exception.
No version restriction or change to runtime dependencies was needed.
The existing locked `packaging` distribution
is now declared directly for the verifier's PEP 508 checks in the development
group without a version constraint. No resolved version changed.

## Reproductions and corrections

| Observation before the correction | Correction and rerun |
| --- | --- |
| Four [store cases](../../tests/unit/discovery/infrastructure/test_checkpoint_failures.py) failed. Malformed pointers and digest damage lacked the required diagnostics. A missing object exposed a file error and a missing stage exposed a validation error. | [StageCheckpoints.load](../../src/domain_kernel/discovery/infrastructure/checkpoint/stage_checkpoints.py) checks pointer bytes, object presence and digest before validating the stage. The unrelated directory I/O error still propagates. |
| A changed request reached replay lookup. Coverage after extraction could enter the local predictor. An interrupted late stage could swallow a missing inference response and return partial work. | The [staged gateway](../../src/domain_kernel/discovery/infrastructure/langgraph_gateway.py) refuses a miss when disconnected without journals. A private signal stops fresh work before prediction, dispatch or fallback. [Handler tests](../../tests/integration/discovery/infrastructure/test_stage_order.py) interrupt after coverage and verification. |
| A disconnected primary still allowed a configured extraction override. Removing route profiles or changing the effective endpoint mode changed checkpoint identity. | The [shared example](../../examples/recover_discovery.py) detaches every provider and the original predictor, retains identity and validates the copy before generation. Ordinary routing remains available on the original. |
| Independent Docling 2.159.1 exposed an additional MediaWiki input. The locked test assumed an identical upstream catalog. A hybrid chunk test attempted to download its vocabulary. | Check every supported SDK input and its extensions, accounting explicitly for the extra upstream format. Stage the hash-verified tokenizer data before the consumer starts. No format was added to the SDK. |
| The first controlled build omitted two tools reported together by uv. The isolated quickstart lacked its source manifest, the bundle denied an observer file open and a protobuf header directory was mistaken for a Java binary. | Parse singular and plural build events. Supply the manifest, open the event stream before the detached consumer's I/O ban and check Java runtime files. Repeat in clean environments. |
| The release preflight test found `sha256sum` but its child lost the tool path on macOS. A discovery ownership check rejected two production types in one module. | Supply only the tool search path in addition to the synthetic environment. Give the private stop signal its own module. Both checks passed on rerun. |
| Synthetic summaries passed with raw inventories naming the wrong interpreter, system or artifact. Each of the three [controls](../../tests/unit/tooling/test_consumer_install.py) reproduced the failure. | Verify the raw installation identity again during reconciliation. All three mismatches failed as required. Rebuilt twice and repeated all 34 installations. |

### First independent review and corrections

The first review applies to the earlier submission. It supersedes that
submission's positive verdicts for REQ-07.3 and AC-08. Both **FAILED**.
AC-10 **FAILED** the completeness controls. AC-04 was **BLOCKED** by
incomplete evidence about isolated builds. AC-07 lacked a fresh process for
intermediate resumption. The following table describes the first set
of corrections. The second review identified further defects.

| Reproducer or missing evidence | Correction and new observation |
| --- | --- |
| Keeping the request ID while changing a table flag or an approved alias could return an earlier accepted relationship. Changes to output limits also collided. | [ExecutionState](../../src/domain_kernel/discovery/infrastructure/langgraph/execution_state.py) includes previously omitted inputs. The decision fixture, request mutations and restoration passed. `rc3/identity-red.log` includes a ninth probe for a continuation without the required mode. It was already refused as unsupported and was excluded from the collision count. |
| A PostgreSQL, inference or matching report containing only one passing test received credit. The locked controls had no separate inventory. | The [catalogue](../../development/consumer_install/scenarios.toml) requires exact identities including parameter variants. On both interpreters truncated copies of each of the three real suites failed. The identity check rejected each of 141 individual combined omissions. Removing each of the 79 controls from in-memory copies of the locked JUnit records also failed. Restoring each case passed. |
| A warm build cache and one complete summary could conceal a second unobserved build. | The installer creates a separate cache per row. [ResolverLog](../../development/consumer_install/inventory.py) checks isolated build requests against phase summaries, including repeated dependencies. The controlled registry exercises static, dynamic and transitive tools and backtracking. |
| Calling the replacement detector's `.predict` directly could raise the expected exception without being counted. | Separate tripwires record both entry points before raising. Offline replay recorded zero entries. Ordinary coverage called the original predictor once. |
| Imports alone could conceal missing runtime packages. The first revised runs also exposed an observer shadowed by Python startup, pytest plugins loading before the probe and an overly broad module patch in the specialty control. | Run [adapter operations](../../development/consumer_install/journeys.py) first. Load the observer from the disposable environment, restrict pytest plugin loading and isolate only the specialty backend lookup. The Java, nested checkout, harness contamination, missing specialty and absent FFmpeg controls all ran. |
| The interruption used the original process. Some restorations lacked both replay modes and operation records. | The [resume process](../../tests/support/discovery/resume.py) started at verification. The [replay process](../../tests/support/discovery/replay.py) observed restored answers with no providers and with fail-on-send transports. JUnit retains commands, handlers, counters, diagnostics and before/after digests. |
| The earlier guidance omitted experimental adapters and the reason for the existing Soup Sieve minimum. | The [profile guide](../releasing.md#profile-coverage-and-limits) names those adapters, the minimum version and the advisory. The [offline guide](../../examples/notebooks/README.md#recover-a-staged-request-offline) explains when older keys cannot establish identity. |

### Second independent review and corrections

The second independent review found two high-priority and three
medium-priority defects. The earlier claims of successful recovery across
the upgrade and complete verification were incorrect. The earlier reader
passed the documented current-version exercise. That observation belongs
to the prior revision. Keep both reviews separate from acceptance.

| Reproducer from the second review | New behavior and evidence in `rc5/` |
| --- | --- |
| The previous writer omitted some request settings. The reader refused a matching 131,072-byte request and returned its response when only that limit changed to `None`. | [ExecutionState](../../src/domain_kernel/discovery/infrastructure/langgraph/execution_state.py) then used one v16 key for every staged request. [The old fixture](../../tests/integration/discovery/infrastructure/test_checkpoint_compatibility.py) is a refusal control. [The lookup writer](../../tests/support/discovery/lookup.py) produces fresh state and compares the entire answer with the fixture's expectation. |
| Removing a complete requirements phase still credited the build. | [ResolverLog](../../development/consumer_install/inventory.py) requires a named environment or the SDK built-in backend for each finished source build and checks environment, resolution and install event counts. See `build_controls.py` and `check_altered_reports.py`. |
| A transient checkout import disappeared before shutdown. | [The observer](../../development/consumer_install/observer.py) verifies the spec and namespace paths at import time. `transient.log` records both temporary module and namespace lookups against the installed package on each interpreter. The restored installations passed. |
| A report could contradict its successful test outcome. | [Trace expectations](../../development/consumer_install/measurements.py) check handler order, fresh reads, interruption, counters and refusal diagnostics. [Installation checks](../../development/consumer_install/installation_evidence.py) reconcile module origins, quickstart output, commands, package versions and dependency check output. See `trace-red.log`, `trace-green.log` and `altered.log`. |
| The exporter could relabel Python 3.14 JUnit results as 3.13 or credit a different revision. | [Test setup](../../tests/conftest.py) records both identities in each source suite. [Control export](../../development/consumer_install/scenarios.py) requires one of each and checks the values before crediting any case. `individual-omissions-3.1{3,4}.log` records the rejection and restoration probes. |

For the upgrade reproduction, `compare_writers.py` used the SDK source
from `git archive e4527aca src` and genuine Word ingestion with scripted
extraction. The previous writer captured a request with the standard
131,072-byte output limit. The installed wheel refused that checkpoint with
the original limit and with `None` on both interpreters. For each of those
two limits, the current writer and reader recovered an exact match, refused
the opposite limit and recovered after restoration. There were zero new
sends during replay and no changed checkpoint bytes. See
`compare-3.1{3,4}.jsonl`.

The new installations also supplied the inputs for `check_altered_reports.py`.
For each interpreter it removed a whole requirements phase in the media
and combined profiles, substituted a checkout origin, emptied the quickstart
and changed five discovery measurements. All 18 copies had updated file
digests. Each was refused for the corresponding defect. Restoring each
file and its digest recovered the original verdict, including any unresolved
advisory. The original reports were never modified.

### Third independent review and corrections

The third reviewer found three high-priority and four medium-priority defects
on the `rc5/` submission. This invalidated the earlier positive claims about
safe recovery and complete installation evidence. The reader's successful
exercise used that earlier revision. The following observations on `rc8/`
precede the next independent review.

| Reproducer from the third review | Correction and rerun |
| --- | --- |
| Changing only `is_table` produced a fresh checkpoint with the old Delivery answer from the response journal. A timeout change also collided in the checkpoint key. | [RequestIdentity.fields](../../src/domain_kernel/discovery/infrastructure/replay/request_identity.py) supplies the semantic provider inputs to both [the journal](../../src/domain_kernel/discovery/infrastructure/local_replay_gateway.py) and [the staged key](../../src/domain_kernel/discovery/infrastructure/langgraph/execution_state.py). Staged keys also include the run ID and effective execution settings. The installed table exercise matched a fresh capture in a shared directory and with a copied journal alone. |
| A valid Delivery object was accepted under the Invoicing pointer. An old unbound object was also accepted. | Each [snapshot](../../src/domain_kernel/discovery/infrastructure/checkpoint/checkpoint.py) carries its request key. [The store](../../src/domain_kernel/discovery/infrastructure/checkpoint/stage_checkpoints.py) checks it before saving and before returning a verified object. Both interpreters rejected a different request's completed and intermediate objects, the historical object and a missing key. Restoring Invoicing recovered its empty answer. See `binding-3.1{3,4}.log`. |
| Removing all events for a dynamic dependency, or just three related events, could hide it. | [The installer](../../development/consumer_install/installer.py) reads distribution metadata from the isolated build environments during backend execution. [Phase checks](../../development/consumer_install/inventory.py) reconcile this observation with uv events. The controlled backend installed builder, helper and dynamic. Both deletions, a missing summary and a missing environment observation failed on both interpreters. See `controlled-3.1{3,4}.log`. |
| A direct loader executed the checkout's configuration module without leaving an import at exit. | [The observer](../../development/consumer_install/observer.py) also checks the origin of executing SDK code. `transient.log` records rejections for direct execution, ordinary import and namespace lookup, then successful restored runs on both interpreters. |
| Swapping installed PostgreSQL and discovery-workflow JUnit reports across Python versions was accepted. | [The detached fixture](../../development/consumer_install/installed_session.py) records interpreter version, site directory, profile, wheel digest and revision. [Reconciliation](../../development/consumer_install/report.py) checks each against the original installation. All four report exchanges failed. |
| Empty lock and harness records, missing registry hashes, reordered or omitted commands and a single observer pair could pass. | [Installation checks](../../development/consumer_install/installation_evidence.py) reproduce the selected lock comparison, compare [test tool metadata](../../development/consumer_install/tools.py), check the command sequence and require process records for the installation and its child readers. [Dependency evidence](../../development/consumer_install/report.py) compares selected file names, hashes and upload times with the retained registry response entries. |
| A stage of `null`, `false`, `0` or `[]` leaked an internal validation error. | Each value produced the nonretryable public error `Unsupported stage. Use a compatible reader or checkpoint.` in [the installed recovery tests](../../tests/integration/discovery/infrastructure/test_offline_recovery.py). Missing stages retain a separate remedy. The damaged copies stayed unchanged and the restored inputs replayed. |

The hard cut uses `model-response-v2` and `document-graph-v17-bound-snapshot`.
There is no lookup of previous keys. A previous journal forced fresh scripted
extraction, coverage and verification. The public Word exercise in
`compare_writers.py` repeated both output limits against the previous writer
and the current wheel. Both old reads were refused on each interpreter.
The current reader recovered each matching capture and refused the other
limit. These checks cover accidental mismatches in a private directory.
They do not authenticate files against a writer who can replace every record.

The initial journal correction included the run ID in provider response
identity. This repeated identical provider work across calls in the installed
workflow test. Run correlation now belongs to the checkpoint alone. The
workflow test and the changed-table control both passed. The earlier red
runs are under `rc6/`, including `journal-red.log`, `pointer-red.log`,
`config-red.log`, `recovery-red.log`, `build-import-red.log`,
`report-red.log` and `trial-reports/`.

The default endpoint decision test then failed on both interpreters. An
offline call under another run ID could miss a saved decision and request
a different group of edges. `rc7/default.log` records the resulting missing
response. [The decision gate](../../src/domain_kernel/discovery/infrastructure/decisions/gate.py)
had supplied the changing time remaining as the journal's request timeout.
It now journals a stable configured budget. [The transport](../../src/domain_kernel/discovery/infrastructure/decisions/gateway.py)
caps a live call at the remaining deadline. The gate retains its outer
timeout and fallback. All nine decision tests passed on each interpreter
in `rc7/decision-rerun-3.1{3,4}.log`. The expanded 36-test run passed in
`rc8/targeted.log`. Both distribution formats were rebuilt.

`altered-installations.py` exercised 38 changes to copies of real installation
reports. These include the four interpreter swaps and alterations to identities,
harness metadata, registry hashes, lock comparisons, commands and process
records. `check_altered_reports.py` repeated the previous 18 counterexamples.
Each probe updated the affected file's digest. All changes were rejected for
the expected reason and each restoration recovered the previous verdict.
See `altered-installations.log` and `altered.log`.

### Fourth independent review and corrections

The previous review found four defects in the evidence and packaging path.
The earlier reported results remain in `rc8/`. The new reproductions and
reruns below are under `rc9/`.

| Failure | Correction and verification |
| --- | --- |
| With a project `.venv`, the producer emitted a checkout-relative interpreter and the verifier rejected its commands. | [IndependentInstaller](../../development/consumer_install/installer.py) recognizes the chosen interpreter before replacing path prefixes. [The runner](../../development/consumer_install/runner.py) rechecks successful observations before returning. Both interpreter runs on Linux used the default project environment. |
| A report with recomputed hashes could substitute a different resolution, truncate the transcript or change SDK metadata. | [ResolverLog and Inventory](../../development/consumer_install/inventory.py) bind the environment, spec, SDK receipt, requested extras, build path and seven-day cutoff to the observed installation. A copied transcript, altered receipt, changed SDK version and incomplete extras each failed. |
| An ignored tool cache in the source tree entered both archives. | The backend excludes tool caches. [Archive verification](../../development/consumer_install/matrix.py) compares SDK paths and contents against the source snapshot. The build reproducer first failed on both formats. The fresh build excluded the marker. Inserting a file into a wheel still failed. |
| A case or punctuation change broke an otherwise equivalent refusal. | [Measurement checks](../../development/consumer_install/measurements.py) compare reason and corrective action separately by word. An equivalent sentence passed. Losing or substituting either part failed. All other measured fields retain exact comparison. |

See `roundtrip-red.log`, `roundtrip-green.log`, `artifact-red.log`,
`artifact-green.log` and the 114 focused passes in `focused.xml`.
For the Pillow exception, all 13 in-suite policy cases and 18 simulated
workflow paths matched the expected result. The latter include another
head or base, an unrelated push, an expired or revised exception, a
separate failing audit, a rerun, a release and a schedule. See `scope.log`.

### Final review controls and test environment

The next independent review reproduced contradictory dependency receipts,
a weakened SDK requirement, malformed advisory data and loss of the media
evidence label. The original installation records passed these
comparisons. The altered copies exposed gaps in the verifier.

- [ResolverLog](../../development/consumer_install/inventory.py) compares
  the final installed count and every package addition with the pristine
  inventory. No missing or surplus additions, removals or replacements are
  allowed. [Project metadata](../../development/consumer_install/matrix.py)
  supplies the expected PEP 508 requirements for both archives and the
  installed distribution, including extra markers and version constraints.
- [The OSV parser](../../development/consumer_install/audit.py) accepts
  an empty result object for a clean dependency and rejects unexpected
  batch or result fields. Error and warning payloads cannot count as clean.
  Eight controls failed before these fixes. Replaying all ten actual altered
  receipts and restored copies on the corrected verifier gave the expected
  refusals and successful restorations.
- [The document check](../../development/consumer_install/report.py)
  requires the full successful result for ODT and media. Both combined
  reports lost credit when only the scripted transcript evidence was
  removed. The actual probe performs real decoding with FFmpeg and Whisper.
  Transcription stays scripted.
- The slim Debian userland lacked jq for the locked PyPI preflight.
  Fourteen skips correctly prevented export. A Python 3.14.10 fixture
  failure remained after providing jq 1.6 for the control processes.
  Under `SOURCE_DATE_EPOCH=0`, adding a cache marker by name tried to
  encode a pre-1980 ZIP date. An explicit `ZipInfo` fixes the fixture.
  The clock remains unchanged.

The first Linux run stopped after 24 installations for these corrections.
See `rc9/linux/without-jq/`, `rc9/linux/log/`, `rc9/reader/`,
`rc10/receipt-red.log`, `rc10/reviewer-control.log` and
`rc10/document-receipt.log`. No observation from that partial run
counts toward the final 34. The original reports retain their fingerprints.

### Fresh installation controls

Copies of the real Linux reports retained a green summary and received
updated file hashes after each mutation. In `rc10/`, `altered-installations.log`
covers interpreter, test suite, harness, registry, command and observer
changes. `altered.log` covers missing build phases, source imports, changed
quickstart output and checkpoint observations. `contradictions.log` covers
foreign or incomplete resolver transcripts, modified SDK metadata, advisory
substitutions and the removal of Python 3.14 PostgreSQL from the full
report. Each restoration must qualify again.

The independent reader and the implementer also changed only the expected
policy sentence on CPython 3.13 and 3.14 respectively. Both installed
runs failed at `get_evidence` on the reopened project. Restoring the original
comparison passed. See `rc9/reader/wrong-sentence.log` and
`rc9/citation-3.14/`. The tested wheel, example and policy fixture are
identical across the two builds.

### Independent reader (AC-09)

An independent reviewer followed the [profile instructions](../releasing.md#verify-independent-installations)
and [setup recipe](../../examples/notebooks/README.md#recover-a-staged-request-offline)
in a clean temporary directory outside the checkout. The reader used
macOS arm64, CPython 3.13.12, uv 0.13.7 and the wheel above. Retained
commands and observations are in `rc9/reader/`. The unmodified example
has SHA-256 `c87a92aa2f04c7a97641b84b0f1985aaf0417a2171dd430a54b0f581ad52d426`.

| Reader task | Independent observation |
| --- | --- |
| Install | `uv venv --no-config --python 3.13 .venv` and `uv pip install --no-config --exclude-newer '7 days' --python .venv/bin/python "domain-kernel[documents,inference] @ file://$wheel"` succeeded. The reader checked 135 compatible distributions, froze them and located the SDK under the new environment with `python -I`. |
| Explain the names | `discovery-workflow` remains an empty installation spelling and `LangGraphDiscoveryGateway` remains a public Python name. The external graph runtime was absent. |
| Refuse and restore | The changed request produced “No saved result matches. Supply the original request and configuration.” The reader kept both directories intact and restored the original inputs. The reopened answer was “The time the recipient signs for the parcel.” The policy citation matched exactly. |
| Check isolation | A stage override takes priority over the default. Clearing only the default would leave extraction connected. The original run made one override and two primary calls. Refusal and replay added none. `diff -r` found no changes to the pointer or six objects. There was one audit record and no journal. |
| Explain limits | The reader identified the core-only sdist, unverified combinations, standalone import limits for specialty and media, scripted transcription, the Soup Sieve constraint and experimental discovery, PostgreSQL and similarity scoring. |

The sandbox blocked native DOCX processing with Xbyak error 11 on the
first attempt. The same example and installed graph passed outside the
sandbox with provider credentials absent and model downloads disabled.
Retain both logs. This reader exercise supplies guidance evidence only.

### Current verification samples

On each interpreter, `rc10/inspect_traces.py` found 399 installed test
occurrences across profiles, including ten SQLite exclusions. The reports
contained 160 named subcases and 376 measurements. The latter included 16
handler traces and 308 comparisons of checkpoint digests, with 84 refusal
diagnostics and 116 fresh-process reads. See `rc10/linux/trace-summary.json`.

Each of the 150 individual omissions from the combined profile failed
the identity check on each interpreter. Copies of the PostgreSQL, inference
and matching reports reduced to one test also failed. The locked suite
provided all 152 mandatory controls on each interpreter. Each of the 304
individual control omissions failed and each restoration passed. The
exporter refused the other interpreter's reports, a different revision
and both substitutions together on each interpreter.

The [generated key checks](../../tests/unit/discovery/infrastructure/test_isolated_discovery.py)
and [report controls](../../tests/unit/tooling/test_consumer_install.py)
run in the locked suite. Two supplemental local Hypothesis exercises are
retained in `rc9/` (installed capture) and `rc10/` (verifier).

- `generated_installed.py` used 24 configurations per interpreter on the
  rebuilt wheel. Seven independent changes per configuration gave 336
  refusals followed by exact restoration. No delegate or predictor ran
  during recovery. The private copy retained the same checkpoint bytes
  and no response journal. A successful read may write an audit report.
- `generated_reports.py` swapped the revision in 40 synthetic installation
  or control reports per interpreter. Each substitution failed and each
  restoration passed. These synthetic Linux reports test the verifier only.

## Acceptance and requirement ledger

This record retains W1, P01/P10, F07/F12 and G1/G6. The production wire 2.0
cutover belongs to #82.

| Handover | Requirements including descendants | Acceptance and verification |
| --- | --- | --- |
| DK1-002.R1 · TD-06.R03 | REQ-01 through REQ-04 and REQ-08 | DK1-002.A1 / DK1-002.V1 cover AC-01 through AC-05, AC-09 and AC-10 |
| DK1-002.R2 · TD-06.R04 | REQ-05 through REQ-08 | DK1-002.A2 / DK1-002.V2 cover AC-06 through AC-10 |

These are local observations unless the row explicitly requires a hosted or
independent result. A successful behavior check cannot offset an advisory.
`NOT_APPLICABLE` below applies only while #120 and #123 remain unshipped.
The [installation controls](../../tests/integration/tooling/test_independent_install.py),
[policy and completeness tests](../../tests/unit/tooling/test_consumer_install.py)
and [installed scenarios](../../tests/integration/discovery/infrastructure/test_offline_recovery.py)
are the executable evidence. In each consumer run retain the original JUnit
cases and per-operation properties alongside the normalized results.

| Criterion | Verdict | Observation |
| --- | --- | --- |
| AC-01 | BLOCKED | The controlled consumer installed eligible sample 2 despite project lock 1. The source import and omitted Python 3.14 PostgreSQL result failed verification. All 34 isolated Linux rows reconciled locally. Hosted enforcement is pending. |
| AC-02 | PASSED | Project, sdist and wheel agree on all eleven extras. The omitted-extra control failed. The 34 Java-free Linux installs include the signature-based definition and exact citation. |
| AC-03 | PASSED | Raw Python and OSV findings retained under the approved #75 exception. Optional-only, conflicting and malformed results failed as required. The locked disposition and frozen pnpm audit passed. |
| AC-04 | PASSED | At 2026-12-26 12:00 UTC, all three roles rejected 604799 seconds and a missing timestamp and allowed 604800 and 604801 seconds. A nested out-of-range version, an unpinned action and a stale lock failed separately. Restored controls passed. The two controlled build environments also exposed missing dynamic dependency phases. |
| AC-05 | PASSED | Fresh builds, unmodified cooldown and successful reruns of affected checks. Earlier failures and the explicit Pillow disposition appear above. |
| AC-06 | PASSED | Installed compact, ordinary, targeted, continuation, held and focused cases on both interpreters. A caught external import was visible to the observer. |
| AC-07 | PASSED | In the revised scope, fresh offline and fail-on-send readers recovered the policy and newly captured lookup answer with citation 1 and no journal. Earlier keys were refused. An authorized fresh process resumed after coverage with only one model call, for verification. |
| AC-08 | PASSED | On both interpreters the installed example rejected changed requests, transposed or unbound snapshots, malformed stages and damaged copies of current checkpoints. Route and predictor counters stayed at zero. Restoring the inputs recovered the full saved responses. |
| AC-09 | PASSED | An independent reader installed the verified documents and inference pair and ran the documented recovery with a connected stage override. See the [reader record](#independent-reader-ac-09). |
| AC-10 | BLOCKED | The local regression, control and reconciliation runs passed. Removing one required Linux result prevented qualification until it was restored. The hosted check run and separate acceptance linked to the implementation PR remain outstanding. |

| Requirement | Verdict | Basis |
| --- | --- | --- |
| REQ-01 | BLOCKED | All D1 installation evidence present locally. Hosted enforcement pending. |
| REQ-01.1 | PASSED | Exact file origins, digest pair and disposable installations locally |
| REQ-01.2 | PASSED | Empty environments, sanitized install command and sample 1/2 control |
| REQ-01.3 | PASSED | Standard and namespace imports, direct loader execution and process records |
| REQ-01.4 | NOT_RUN | Both quality jobs invoke complete reconciliation. The local omission control failed as intended. No hosted run on this revision. |
| REQ-02 | PASSED | Both interpreter matrices on Debian with no Java runtime |
| REQ-02.1 | PASSED | 17 fresh Linux installations per interpreter |
| REQ-02.2 | PASSED | Pristine adapter operations, paired controls and exact installed case inventory above |
| REQ-02.3 | NOT_APPLICABLE | OwlStruct has not shipped |
| REQ-02.3.1 | NOT_APPLICABLE | Warehouse OWL import under #120 |
| REQ-02.3.2 | NOT_APPLICABLE | Independent warehouse export under #120 |
| REQ-02.4 | NOT_APPLICABLE | Matching OwlStruct implementation under #123 |
| REQ-02.5 | NOT_APPLICABLE | Real companion wheel per supported platform under #123 |
| REQ-02.6 | PASSED | Core and ontology contain no SABRINA companion |
| REQ-02.7 | PASSED | No system Java in the Linux container and no bundled runtime in the installed profiles |
| REQ-02.8 | NOT_APPLICABLE | Compressed wheel and download budgets under #123 |
| REQ-02.8.1 | NOT_APPLICABLE | SDK wheel below 2 MiB |
| REQ-02.8.2 | NOT_APPLICABLE | Core below 10 MiB |
| REQ-02.8.3 | NOT_APPLICABLE | Reasoning below 75 MiB |
| REQ-02.9 | NOT_APPLICABLE | Structural OwlStruct import and export with zero worker starts under #120 |
| REQ-02.10 | NOT_APPLICABLE | No downloads during reasoning under #123 |
| REQ-02.11 | NOT_APPLICABLE | Independent consistency, entailment and non-entailment probes under #123 |
| REQ-03 | PASSED | Locked and independent audits with the approved temporary Pillow disposition |
| REQ-03.1 | PASSED | Recomputed per-row lock comparison after independent resolution |
| REQ-03.2 | PASSED | Active metadata edges, nested extras and invalid-version control |
| REQ-03.3 | PASSED | Fresh per-row caches, build environment observations, phase counts, registry hashes, dated files and twelve clock cases |
| REQ-03.4 | PASSED | GHSA-rr9w-vmjp-9cg9 remains unpatched. The only approved finding is recorded above. Every other finding still blocks. |
| REQ-03.5 | PASSED | Full commit pins and rejected mutable ref |
| REQ-03.6 | PASSED | Generated action lock verified online and stale entry rejected |
| REQ-03.7 | NOT_APPLICABLE | Independent companion and native component inventory under #123 |
| REQ-04 | PASSED | Reproductions, corrections and fresh runs under the amended security scope |
| REQ-04.1 | PASSED | In-scope evidence and recovery defects corrected. Pillow risk explicitly accepted for #75 only. |
| REQ-04.2 | PASSED | No constraint introduced or tightened |
| REQ-04.3 | PASSED | Rebuilt the pair and repeated all 34 installations with new environments and caches |
| REQ-05 | PASSED | Installed distribution and stage checks |
| REQ-05.1 | PASSED | Core quickstart and portable consumption |
| REQ-05.2 | PASSED | No external graph distribution in the inventory |
| REQ-05.3 | PASSED | Compact purpose, repair and key replay |
| REQ-05.4 | PASSED | Handler traces, ordinary transport calls and surviving lookup code |
| REQ-05.5 | PASSED | Empty extra accepted |
| REQ-05.6 | PASSED | Existing gateway import and execution |
| REQ-05.7 | PASSED | No external graph import attempt |
| REQ-06 | PASSED | Completed and intermediate checkpoints |
| REQ-06.1 | PASSED | Exact full responses for the current delivery and lookup captures |
| REQ-06.2 | PASSED | Zero sends with recording transport |
| REQ-06.3 | PASSED | Original fixture SHA-256 unchanged |
| REQ-06.4 | PASSED | Resume immediately after coverage |
| REQ-06.5 | PASSED | No new response journal |
| REQ-07 | PASSED | Refusal and restoration checks |
| REQ-07.1 | PASSED | Verified missing-stage mutation |
| REQ-07.2 | PASSED | Verified unknown-stage mutation and four incorrect stage types |
| REQ-07.3 | PASSED | Document, context, profile, lookup text, table, alias, pin, pending concept, execution and output limits, journal reuse and request binding on restore |
| REQ-07.4 | PASSED | Primary, extraction, verification and decision counters, detector entry and direct callback |
| REQ-07.5 | PASSED | Public nonretryable inference errors |
| REQ-07.6 | PASSED | Checkpoint names and bytes compared before and after each attempt |
| REQ-07.7 | PASSED | Corrupted bytes with original digest |
| REQ-07.8 | PASSED | Referenced object absent before and after |
| REQ-07.9 | PASSED | Malformed digest, including arbitrary pointer bytes |
| REQ-07.10 | PASSED | Refusal-specific reason assertions |
| REQ-07.11 | PASSED | Separate remedy assertions |
| REQ-07.12 | PASSED | Route map, effective decisions, detector profile and ordered label controls |
| REQ-07.13 | PASSED | Original identities, authorized extraction and real predictor entry |
| REQ-08 | PASSED | Independent outside-checkout exercise with the final wheel |
| REQ-08.1 | PASSED | Reader installed documents with inference and checked the origin and inventory |
| REQ-08.2 | PASSED | Reader explained the retained empty extra and Python gateway |
| REQ-08.3 | PASSED | Exact setup example with a connected extraction override |
| REQ-08.3.1 | PASSED | Reader matched the full original response and exact policy citation |
| REQ-08.3.2 | PASSED | Reader explained override precedence, handled the refusal and recovered without sending |
| REQ-08.4 | PASSED | Reader identified limits, the Soup Sieve constraint and experimental integrations |

## Regression record

Use the repository root, pinned tools and a disposable `DK_TEST_POSTGRES_DSN`.
The [CI workflow](../../.github/workflows/ci.yml) and [release guide](../releasing.md)
give the exact build paths, Python extras and environment preparation.

| Check | Local result |
| --- | --- |
| `uv build --no-sources` twice, comparing the separate output directories | PASSED |
| `uv run --locked --no-sync python -m development.package_checks` with each interpreter and both artifacts | PASSED, 14 locked profiles each and 540 exports checked on both core formats. Each combined suite had 100 passes and five PostgreSQL-only exclusions on SQLite. |
| `uv run --locked --no-sync python -m development.consumer_install run` for both interpreters and `verify` | PASSED, 34 independent Linux reports on the same pair. The temporary Pillow disposition applies to 12. |
| `uv run --locked --no-sync pytest -q tests/integration/discovery` | PASSED, 391 tests. One separate document-window case needs local pinned layout and OCR assets and was skipped. |
| Targeted policy, workflow, isolated installation and checkpoint controls on both interpreters | PASSED, 152 required controls per interpreter. The [directory controls](../../tests/unit/discovery/infrastructure/test_isolated_discovery.py) rejected the original, a link and each journal. |
| `uv run --locked pre-commit run --all-files` | PASSED, including BasedPyright, Ruff, fast tests and repository hygiene. |
| `uv audit --locked` | FAILED on Pillow |
| `bash development/audit_locked.sh` | PASSED under the approved #75 disposition. The raw finding is retained in `locked-audit.log`. |
| `pnpm install --frozen-lockfile` and `pnpm audit:docs` | PASSED using native pnpm 12.30.1 |
| `gh actions-lock --verify --no-narrow` | PASSED for three workflows. The set of pinned actions was unchanged. |
| `bash development/check_action_controls.sh` and `actionlint .github/workflows/ci.yml` | PASSED, including both intentional failures and restoration |
| SDK suite with locked CI extras and PostgreSQL on CPython 3.13.12 | PASSED, 2,154 passes, 11 skips, six notebook cases deselected and 89% combined coverage |
| SDK suite with locked CI extras and PostgreSQL on CPython 3.14.3 | PASSED, 2,154 passes, 11 skips, six notebook cases deselected and 89% combined coverage |

The SDK runs used dedicated locked environments with five disjoint groups
per interpreter and `pytest -m "not notebook" --cov`. The five JUnit reports
for each interpreter covered all 2,165 selected cases across 165 modules
from a separate collection. Both unit groups passed all 1,084 tests. Skips cover
five SQLite exclusions, the Docling layout and OCR assets, the manufacturing
originals and four optional ROBOT engine cases. The notebook suite runs
separately in CI.

The `rc6/` trial exposed a discovery ownership violation. Giving the shared
identity function a named owner and documenting the key check corrected it.
Before the SDK trial was stopped, its progress logs also marked failures
at the SHACL obligation case on 3.14 and the review ordering property on
3.13. Their causes were undetermined. All three checks passed in the
162-test focused rerun and the full `rc7/` unit groups. The older failure
under `rc4/first-pass-3.14/` remains available separately.

The first Python 3.14 unit group in `rc8/` failed one SHACL obligation
case with `unsafe_constraint` after 2.582 seconds. The parser limit is
2.5 seconds. The exception alone cannot establish the cause. The entire
1,052-test group passed under the same source, settings and limits on
rerun. That case took 1.206 seconds. The first coverage report consumed
the individual coverage files. Recombining with only the new unit file
gave 53% coverage for that group alone. All four integration groups were
then repeated. The final Python 3.14 coverage and control export use the
five passing groups from the rerun. See `rc8/first-pass-3.14/`,
`rc8/unit-only-report-3.14/` and `rc8/retry-3.14/`.

### Independent technical review

**PASSED** for the corrected implementation and all 34 Linux rows on the
diff above. The reviewer compared the 1,632-file snapshots, confirmed
the identical artifacts and inspected all 2,306 installed entries, 798
JUnit cases across profiles and the raw control exports. The independent
checks also rejected ten altered wheel or sdist requirement sets, including
a changed marker, a removed minimum and a duplicate requirement. The
reviewer found no remaining material implementation defect in the approved
scope. See `rc10/reader/inspect-originals-complete.log`,
`rc10/reader/final-raw-evidence.log`, `rc10/reader/archive-metadata-clean.log`
and `rc10/reader/paired.log`. The full SDK groups were reconciled separately
in `rc10/coverage-inspection.log`.

The previously failing Python 3.14 archive control also failed in the
superseded macOS run. Both corrected Python 3.14 runs passed it, with
the same CI clock. The full SDK suites and installation checks all use
the final candidate. The earlier locked package and standalone discovery
runs used the same SDK code and artifact digests.

### Acceptance boundary

A separate acceptance record must cover actual installations, dependency
controls and offline checkpoint behavior. Attach it to the tested revision
in the implementation PR after the required hosted checks. The local
Debian run cannot certify the GitHub job dependency graph or required
checks. Merge remains a human action. Close the issue only after integration.

When the deferred profiles ship, repeat both artifact formats across supported
platforms. Withhold a companion wheel, change its digest and substitute a native
component independently. Test distinct compressed wheel accounting and each
strict budget at the limit and one byte on either side. Use the reviewed warehouse
mapping and actual worker. A timeout is inconclusive. Keep acceptance separate
from review and repeat release checks under #99.
