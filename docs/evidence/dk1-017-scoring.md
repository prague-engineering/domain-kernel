---
schema_version: 1
id: dk1-017-scoring-2026-12-28
type: verification
created_at: "2026-12-28T02:36:18Z"
producer:
  skill: domain-kernel-testing
subject:
  work_id: DK1-017
  base_revision: e37cec72227b5a8388a66f4800139fcec2527aa3
  workspace_state: dirty
  change_reference: "git-tree:9d178f2892784156cb64aa4bc26044c7a1c690d7"
tags: [evaluation, evidence, scoring, public-api]
references:
  - {kind: issue, ref: "https://github.com/prague-engineering/domain-kernel/issues/89"}
evidence:
  - {kind: design, ref: docs/evidence/dk1-017-scoring-design.md}
  - {kind: contract, ref: docs/architecture/guarantees-and-verification.md}
  - {kind: consumer, ref: development/public_api/consumers/evaluation.py}
  - {kind: test, ref: tests/unit/evaluation}
  - {kind: test, ref: tests/integration/evaluation}
---

# DK1-017 offline scoring verification

[Issue 89](https://github.com/prague-engineering/domain-kernel/issues/89) at
2026-12-26T15:06:54Z. The SHA-256 of the GitHub body, including its final newline,
is `aff570a3e8f27dc0f70b28ba07811bd5bf33de3c018d46a9c3cebfc8069ad0b1`.
The [design](dk1-017-scoring-design.md) records the integrated #88 prerequisite,
adjacent issue boundaries, intended results and test allocation.
The [contract](../architecture/guarantees-and-verification.md#grading-saved-observations)
describes the caller's responsibilities.

The follow-up review covers Git tree
`9d178f2892784156cb64aa4bc26044c7a1c690d7`. See the
[correction results](#follow-up-review-corrections) for the later failures,
retests and independent decisions. To reconstruct this tree, start a
temporary index at `eff2b3596c69830f621864e32167241c97801020`, add
`src/domain_kernel/_evaluation` and `tests/unit/evaluation` from the
corrected branch, then run `git write-tree`. This retains the previous
version of the evidence file so the new results do not change their own
review subject.

The original tree `9e4abca0b17c1866bd5c0cf1a3782b0be7d567d1` covers implementation, tests, consumer,
manifest, architecture and plan. This verification record is excluded from
that fingerprint so sign-off cannot change its own subject. It can be
reconstructed with a temporary index based on `e37cec72227b5a8388a66f4800139fcec2527aa3`,
adding only the paths in the reviewed diff and calling `git write-tree`.
Review the complete comparison with
`git diff e37cec72227b5a8388a66f4800139fcec2527aa3 9e4abca0b17c1866bd5c0cf1a3782b0be7d567d1`
in the original checkout.

**Result PASSED.** All 113 terminal requirements and AC-01 through AC-08 passed.
See [independent sign-off](#final-independent-sign-off), [acceptance controls](#acceptance-controls),
[verification runs](#verification-runs) and [individual observations](#requirement-observations).

## Temporary Pillow disposition for PR #159

On 28 December 2026 the maintainer authorized the same limits as
[#158](dk1-016-evaluation-cases.md#temporary-pillow-disposition-for-pr-158)
if the audit failed again. The [first locked audit](https://github.com/prague-engineering/domain-kernel/actions/runs/52252408422/job/161586550625)
reported only [GHSA-rr9w-vmjp-9cg9](https://github.com/advisories/GHSA-rr9w-vmjp-9cg9).
The [OSV record](https://osv.dev/vulnerability/GHSA-rr9w-vmjp-9cg9) was unchanged
and listed no fix. [PyPI](https://pypi.org/project/pillow/) still listed
Pillow 13.0.0 as the latest release. Controlled CI inputs allow testing
to continue while the ImageMath process crash risk remains.

The [locked audit](../../development/audit_locked.sh) covers only SDK 0.1.0a1
on the same-repository branch `feat/89-evaluation-scoring` in
[#159](https://github.com/prague-engineering/domain-kernel/pull/159) against
`main` at `e37cec72227b5a8388a66f4800139fcec2527aa3` and the first CI
attempt on its confirmed merge from that base. The
[installation checks](../../development/consumer_install/pillow.py) require
approval from the audit for the same revision. Only transitive Pillow
13.0.0 in the six existing document profiles qualifies. The reports retain
the finding. Other findings still block and the seven-day cooldown remains.

The [scope tests](../../tests/unit/tooling/test_pillow_exception.py) verify
approval and refusal. Missing evidence, an advisory change, a newer release
or 7 January 2027 at 00:00 UTC ends this exception, whichever comes first.
Remove it and repeat both audits when ordinary enforcement resumes.
This CI change is separate from the scoring revisions reviewed below.

## Reference observations

All inputs are synthetic or existing development fixtures. No live reader,
model judge, paid service or protected evaluation material participated.
The protected split in the grant test is a workflow surrogate. The host,
grant changes and fault timings are controlled. Exclusive publication uses a
real local filesystem. These checks do not establish remote filesystem
durability, the honesty of an external host, or independence of real people.

The [orders example](../../development/public_api/consumers/evaluation.py)
pins the following map. Source A line 1 establishes the promise, source B
line 1 the arrival and both together the order. B line 2 belongs to PO 72.
An additional proven fact about that order is outside the three targets.

| Fact | Source and model role | Attribute slot and part | Event slots and parts |
| --- | --- | --- | --- |
| 12 May | A1 promised, commitment | order.promised_date | promise.date |
| 15 May | B1 received, arrival | order.received_date | receipt.date |
| PO 27 | A1 and B1 order number, identity | order.number | order.number and the order target of promised_for and received_for |

Hand counts below are independent of the scorer. Both approved answers pass
the distinction, shared identity, join, equality and cardinality probes.
All other structural kinds on these two reference rows are empty with 0/0
precision and 0/0 slot recall. Each additional submitted proof link still
counts even when the passage occurs elsewhere.

| Answer | Shared | Concept precision and slots | Relationship precision and slots | Resolved, supporting, complete |
| --- | --- | --- | --- | --- |
| Attributes | 3/3 | 1/1 and 1/1 | 0/0 and 0/0 | 2/2, 4/4, 3/3 |
| Events or approved inverse | 3/3 | 3/3 and 3/3 | 2/2 and 2/2 | 2/2, 8/8, 5/5 |
| Events and repeated receipt | 3/3 | 3/4 and 3/3 | 2/2 and 2/2 | 2/2, 9/9, 6/6 |

In the independent wrong-endpoint variants, the receipt and required
identity lost credit together. The promise remained, giving 1/3, concept
precision and slots 3/3, relationships 1/2 for both, 2/2 resolution,
6/8 supported links and 4/5 complete claims. The attribute-selected
hybrid retained 2/3 with concept precision 0/2, concept slots 0/1,
relationship precision 0/1, relationship slots 0/0 and evidence counts
2/2, 3/6 and 2/4. These counts apply to the particular partial inventories.

### Reproducible identities

Compute SHA-256 on the canonical bytes independently of each artifact's
digest accessor. Recreate both reference reports with `example(events=False)`
and `example(events=True)`. For the history control use `sample(protected=True)`
in the [judgment test](../../tests/integration/evaluation/test_judgments.py).
The two graders disagree on the same recorded receipt. The third person cites
both original votes. For the child set use the original digest as parent,
change only the adjudicator verdict to `REJECT` and use the rationale
`Rechecked conflicting evidence`. Reversing the adjudication adds a child set and changes
shared recovery from 3/3 to 2/3 without modifying any earlier bytes.

| Record | SHA-256 |
| --- | --- |
| Case | `2e4ff40809987922c26f66931c226f9ed841cc63aee8aa4c2a250530243f13ed` |
| Input | `3991384fbc4fb7b094552cfb4f793ab4b54e60ef648eab6958ae2402e7f54639` |
| Bound key | `b0a8094263bdd8801590a38b84a3349e606cf1b08c82a7c6c410faf7bfdc37ec` |
| Manifest | `7473c5f5844036c734ada1a45d31918ef01d16ec64ed7dee76d7b7850d55a22c` |
| Guide | `002dd262d8d5b3a089f3195015c0b71692f99c777fec52380cad03b28a12a488` |
| attributes output | `fd563fdaa6eb10d643f345074a711e67a701489ef2d93389cedf58816e308ec1` |
| attributes seal | `cc84a9ee4839690a7d00e4c164287bdd27a76ff7eff9ec57be779ca903c5fb0a` |
| attributes report | `2a42053be74841d477641783e1281ee1b719a8beab0855a42a1fe04c937dbdf2` |
| events output | `83e16aff8b6b15c0d94a62d51a11ba24cfa4289a1a369dce34c18640c131fd2d` |
| events seal | `c58d3067752fcf90dde1a3fa94fad16140071e4f1f991f831bd4c82147073759` |
| events report | `c022c90ab1217621167bf9e85769cb94d2687c7875bdcc3602f0e5485f819a8c` |
| Surrogate seal | `11cf046aebe1fe6077fc2325a5b2d4f43d3f586d5fc1ce9cb1aea0e5a677e015` |
| First judgment | `4a9b05bda187f0275aabc8f3dcb0a86394e15214a9c3fb0e6457c7f6618a1d91` |
| Second judgment | `c607cc4f51ec502c3ebba18213874b94860c445a73802fa10c8e9fe5c65feb89` |
| Adjudication | `26b7abc74b587817a0a45b7ecbede0cd952719445864c09ac7b8934ecf718d8c` |
| Original set | `6778219be7afbd276be0ef725d7a172fa0bf0356ae175a27dfd211e009843ce9` |
| Correction | `1b5703b21057686b48003eb753aeb2296854b0407ec359bc5defe9a3b57b716e` |
| Earlier report | `e4e7bfe3e65a7b561ea8c7930365cbff79965b4749f5f2350223101fb889800d` |
| Revised report | `4d791e9927e0b73e2cbacb8156f3ae54f9b840fbb91ae4739fee224b0b6376d2` |

## Independent verification

### First review and corrections

Engineering and acceptance both returned **FAILED** for tree
`5e45cde1a8e87b121d4b6b3994e3254bf48666f7`. The acceptance reviewer passed
AC-02, AC-05 and AC-06. AC-01, AC-03, AC-04, AC-07 and AC-08 failed.
The engineering reviewer ran 99 passing tests. Independent acceptance ran
221 passing tests and checked both clean installations. Independent adversarial
examples still exposed the following errors.

| Finding on the first tree | Change and regression observation |
| --- | --- |
| A caller linked a new mapping to a prior unaligned answer without blind review | Direct mapping changes refuse. The cohort path requires a new rubric, all assigned observations and authorized mapping decisions. |
| Pending mapping yielded 3/3 agreement or 0/1 slots and a failed threshold | Either selection mode now yields unknown slots and agreement. The policy returns incomplete. |
| A missing critical order identity passed at 50% | 2/3 remains a measurement. The critical miss vetoes acceptance independently. |
| Empty output invented a merge and split. Unrelated positive facts triggered another question's prohibition. A cross-order join passed co-reference. | Missing roles are named misses. Question-local checks, explicit prohibited facts and endpoint validation distinguish the counterexamples. |
| Valid dates masked a second contradictory answer | The answered-error count is 1/1 with the contradiction retained. An abstention alongside assertions cannot pass. |
| Typed and additional links bypassed direction or endpoint checks | Both use the same validated endpoint inventory. Reversed typed links score 0/1 and unresolved extras earn no precision or agreement credit. |
| Fresh local IDs on a repeated typed owner erased valid credit | Normalize owner-local identities while preserving references to the original. Either order of the copies retains 1/1 shared credit and 2/3 concept precision. |
| Typed rule and measured clause kinds conflicted | Rule bodies survive classification as a clause or constraint. Both retain independent slot counts. |
| Separate partial copies formed a nonexistent complete order | Split slots cannot pool incompatible parts. The shared denominator stays fixed. |
| Two usable cases in one family divided minutes by one | The family measure remains 1/1, active minutes per case are 2/2. |
| A citation used exclusively outside the profile could affect a common threshold | Keep raw resolution at 2/3 and apply the scoped 2/2 to the policy. |

The [additional controls](../../tests/unit/evaluation/test_boundaries.py),
[graph tests](../../tests/unit/evaluation/test_support.py) and
[revision tests](../../tests/integration/evaluation/test_judgments.py) retain
the reproductions. Earlier failures remain part of the record.

### Second review and corrections

Engineering and acceptance both returned **FAILED** for tree
`ec9885c089e070c2075ce74c9219e59f52ddaefa`. Both confirmed the preceding
fixes. The engineering reviewer ran 109 tests. The acceptance reviewer ran
231 tests and both installed consumers, passing AC-02, AC-05, AC-06 and
AC-07. Independent probes still failed AC-01, AC-03, AC-04 and AC-08.

| Earlier reproduction | Corrected behavior |
| --- | --- |
| A bad typed order beside the correct one zeroed both rows depending on byte order | Each occurrence is checked at its own root. Both orders and either expected shape retain 3/3 semantic credit, 1/2 precision and 1/1 slots. Only the invalid copy fails. |
| Removing the supplier invalidated independent acceptance checks | The dependent relationship scores 0/1 and both unaffected checks keep 2/2. |
| A probe error changed from 0/1 to 1/1 when a local ID matched its name | Separate issue origins and explicit probe questions produce 1/1 in either spelling. |
| A wrong arrival affected both questions on one order. A correct promise failed a prohibition applicable only to arrival. | Each assigned claim retains its question. One wrong answer gives 1/2. The correct shared record passes and a prohibited arrival still fails. |
| The approved inverse missed the one-link check | The selected direction identifies the same bound in either direction. A second occurrence allowing two links fails the near miss. |
| Fractional effort hid the number of cases | 90000 active milliseconds over two usable cases in one family give 3/4 minute per case. Both inputs remain visible. |

A local verification run on tree `739e74795e5db60afcb31810d318804cac736e83`
passed 1245 fast tests but the hook detected changes to a property test and
two documents during the run. The next tree includes those edits. The SDK
was unchanged between these trees. Only the subsequent complete run counts
for sign-off.

### Final independent sign-off

Both independent reviewers verified the issue body and compared
`9e4abca0b17c1866bd5c0cf1a3782b0be7d567d1` with
`e37cec72227b5a8388a66f4800139fcec2527aa3`. Both reran previous failures
against a fresh archive. These are local review decisions on the pinned
change. They confer no GitHub approval or release authorization.

- **Engineering review PASSED.** The engineering reviewer checked all 35
  files against Git objects, the complete changes and standards, the
  archived public consumer and lazy imports. All 113 evaluation and
  procurement tests passed offline on Python 3.13.12. Independent controls
  rejected twelve adverse typed edits, exercised four process guard and
  decision combinations and denied five different grants at each judgment
  boundary. No material findings remained.
- **Independent acceptance PASSED.** The separate acceptance reviewer
  passed AC-01 through AC-08, 235 archived SDK, public API and historical
  tests and isolated typed consumers on both interpreters. Independently
  prepared expectations reproduced the reference counts, all prior
  counterexamples, twelve adverse shape controls, typed clauses and
  constraints and the policy and history checks. The independent build
  matched the wheel digest below. A second disposable control using the
  `six` package was detected at both dependency boundaries.

The reviewers used separate private records and controls. The installed
acceptance fixture applied the revised rubric to three arms. It measured
542000 ms elapsed, 173 tokens including 22 cached and 227 EUR micros
including 77 on failed work. With a 25 basis point tolerance, a 7500
basis point observation passed a 7525 minimum and failed a 7526 minimum.
These inputs differ deliberately from the repository tests in the tables below.

The acceptance reviewer suspended an actual writer after authorization
and withdrew the grant before publication for both the original and the
correction. The second check denied each write, no new destination
appeared and no earlier file changed. A separate run with identical
inputs at both checks produced one complete file each. Independent
readback, competing writers, interruptions on each side of the link and
old and new policy decisions were exercised. Repeated grading under
opposite advisory labels made zero host and network calls on both
installed versions. The independent judgment fixture has its own IDs.

| Independent control | Original SHA-256 | Corrected SHA-256 |
| --- | --- | --- |
| Judgment | `808742aab29767396cebd9a16681b714d33a851c43e01a7e73ac41781396bacc` | `4a72a7b049b2b4b5bc8218bc02327d4f93b7ff777654e75dd407861a9d3cad99` |
| Report | `ba112004ee7272106bd806e23afb4f1881745b6a2d407e518bdff5d81b509df6` | `571cff9d05dcee3cdb07c5e964b465801e0586f9a6b78db67a5c4f3f150b5941` |

Earlier verdicts remain recorded above. The original workspace also keeps
the separate reviewer logs in ignored local folders under
`local/dk89/engineering/` and `local/dk89/acceptance/`.

### Follow-up review corrections

Five regression tests failed on `eff2b3596c69830f621864e32167241c97801020`.
They passed on `4b9685e6d3d373e1285d164d74b6a7c3f6e17f18`. Independent
acceptance **PASSED** its five controls and 240 focused tests on that tree.
Engineering review **FAILED** a combined control. An uncited decision or
order could supply a local ID while a different copy earned the credit.
Even a 100% recall policy passed this answer when the missing evidence
carried warning severity. Two further regressions reproduced that failure.

On `bb841fa589b0b0152c76dd423116db3c4299c543`, independent acceptance
**PASSED** with 242 focused tests. Replaying 28 cases per interpreter
confirmed the correction of eight false passes. Engineering review
**FAILED** a further control.
Two supported copies assigned the same attribute ID to different fields.
Renaming the IDs or reordering the declarations changed the verdict.
The new [collision regression](../../tests/unit/evaluation/test_support.py)
failed on this tree.

On `9d178f2892784156cb64aa4bc26044c7a1c690d7`, conflicting uses of a
referenced ID invalidate the affected bindings. Consistent copies retain credit.
[Alignment](../../src/domain_kernel/_evaluation/domain/alignment.py) checks
each owner once and gives the dependent checks its supported copies.
The [binding checks](../../src/domain_kernel/_evaluation/domain/structures.py)
resolve exact guards and attributes before normalizing local IDs.

| Control | Observed outcome |
| --- | --- |
| [Decision copies and local fields](../../tests/unit/evaluation/test_support.py) · REQ-01, REQ-02, REQ-09 | Either copy order keeps 1/1 process precision and 2/3 decision precision. A missing, unsupported or incompatible guard owner yields 0/1 and fails. An uncited order cannot supply a rule trigger or semantic link for a fresh copy. |
| [Typed endpoints](../../tests/unit/evaluation/test_support.py) · REQ-01, REQ-02 | The two purchase-order relationships score 2/2 with both endpoints supported and 1/2 without receipt evidence. Explicit and implicit references agree. |
| [Receipt limits](../../tests/unit/evaluation/test_boundaries.py) · REQ-01, REQ-04, REQ-09 | Requiring exactly one receipt fails the probe and policy in either direction despite 3/3 recall. A bound on the promise leaves the receipt probe unchanged. |
| [Empty lines](../../tests/unit/evaluation/test_support.py) · REQ-03 | With three valid locations and one empty, trailing or absent line, 3/4 resolve. The private key still requires every location to exist. |
| [Error changes](../../tests/unit/evaluation/test_comparison.py) · REQ-06 | Renaming an occurrence adds and removes zero errors. An extra wrong date adds three critical errors on the new copy. Correcting it retains the earlier IDs in the removal record. |

Independent engineering review **PASSED** for this tree. The reviewer
verified all 37 changed files against Git and ran 121 evaluation and
procurement tests. All five original controls, both unsupported-owner
reproductions and 115 additional synthetic cases passed. The latter
included 28 two-guard, 36 field and 51 partial-owner and reference cases.

Independent acceptance **PASSED** on clean Python 3.13.12 and 3.14.3
installations. Each ran 128 new field identity controls and exact replays.
All 16 conflicting variants now fail with 0/1 shared recall. The earlier
tree passed eight of them. Unrelated relationships retain 1/1 precision
and concepts retain 2/3. The reviewer reran prior controls, passed 243
focused tests and detected the deliberate dependency addition.

Local reruns passed Ruff, strict BasedPyright, 1,253 fast tests, 121
evaluation and procurement tests with networking denied, 100 generated
examples with seed 891728 and 173 SDK, architecture and tooling tests.
The selections overlap. The original two reference reports retained their
SHA-256 digests. Wheel and source checks passed on both interpreters with
only the core dependencies. The independent build reproduced wheel SHA-256
`440b35e4f8025b5f0d6430f2d6f79f5e38769107a22f5d93eb4e80c535fd6d72`.
The [original runs](#verification-runs) below remain specific to the
initial implementation.

## Acceptance controls

The [design](dk1-017-scoring-design.md#verification-and-traceability)
allocates individual controls. Test links below lead to concrete fixtures
and assertions. The acceptance reviewer also worked from independently
prepared inputs and counts.

| Criterion | Independent expectation | Observed outcome | GE-117 |
| --- | --- | --- | --- |
| AC-01 | Three shared targets, separate inventories, no hybrid or single reversed end | Both 3/3 with the structural rows above. Inverse 3/3, bad join 1/2 links and veto, hybrid incomplete. Revised blind rubric applied to the complete roster. | PASSED |
| AC-02 | Two real citations, one supporting link, one incomplete claim | 2/3, 1/3 and 0/1 become 1/1 complete after the compatible addition. Mixing groups stays 0/1 despite 2/2 support. Each separate marker loss gives 1/2. | PASSED |
| AC-03 | Distinguish errors, empty and missing, conflicts and abstention | All twelve diagnostic categories exercised. 0/0 has a reason, missing required is 0/3 with unknown precision. Conflict detection and correct alerts each 1/2. Appropriate, wrongful and answered error are 1/2, 1/3 and 1/3. | PASSED |
| AC-04 | Compare retained stages and count time on failures. Exclude replays | Draft 1/2 precision persists. Arrival lost, restored and lost again. Agreement 3/4 with extra, 1/1 with two 1/2 recalls, 0/0, 0/3 or unavailable as applicable. Five active minutes plus one failed give 6/1. Trial count stays one. | PASSED |
| AC-05 | Deny bad identities and revoked publication for original and correction | Both boundaries reject invalid sets. Grant sequence true then false leaves no destination. True twice permits independent readback. Earlier file unchanged. | PASSED |
| AC-06 | Two first votes, third principal and a new immutable set. One winner | Reused principals and wrong vote links refused. Two writers give one success. Interrupt before link gives absence, after link gives a complete readable set. Original 3/3 and corrected 2/3 reproduced. | PASSED |
| AC-07 | Compute exact policy by hand, vary tolerance, evidence and advice | 3/4 meets 7510 minus 10 basis points and misses 7511 minus 10. Known failure wins over missing proof. Incomplete without decisive failure. No thresholds give no verdict. Frozen policy survives mutation. | PASSED |
| AC-08 | Offline SDK and history remain usable with unchanged dependency set | Both package formats and Python versions passed. Disposable added dependency detected, changed or absent observation refused, historical zeros preserved. Both independent reviews passed. | PASSED |

## Verification runs

All rows concern the original tree `9e4abca0b17c1866bd5c0cf1a3782b0be7d567d1`.
Test selections overlap and their counts should be read separately.

| Surface | Observed result | GE-117 |
| --- | --- | --- |
| Formatting and static checks | Ruff lint clean, 1509 files formatted, BasedPyright zero errors, warnings or notes. All-files pre-commit including the fast suite passed. | PASSED |
| Fast suite | 1245 passed, 1158 integration cases deselected in the separate provisioned run. | PASSED |
| Focused suite | 257 passed covering evaluation, procurement, SDK public API, architecture and reference generation. | PASSED |
| Network denied | 113 passed including the immutable file tests and original comparison controls. Statement and branch coverage combined for the evaluation package was 94%. | PASSED |
| Generated examples | Seed 891728. Hypothesis generated 100 passing cases with no rejects or failures. Random order of five emissions, zero through five copies and both link directions. Expected 3/3 semantic credit, 3/(3 + copies) concept precision, 2/2 links and 3/3 overlap with attributes. Reopening and rescoring yielded identical bytes. | PASSED |
| Extended model checks | 457 passed with real model contracts, file-backed SQLite, temporary PostgreSQL, LinkML, ontology, ROBOT 1.9.11, evaluation and historical controls. | PASSED |
| Documentation | Ten tasks succeeded including the browser suite. Two tasks used local cache. | PASSED |
| Distribution | Core wheel and source packages passed on both interpreters. Fresh resolution and added-dependency controls passed. | PASSED |

There are no outstanding mandatory checks for #89. Unrelated integration
suites, hosted CI, live inference, use of protected data, execution defaults
and release operations are outside these claims. The policy has no embedded
automation thresholds. #90 owns those defaults. Authority and grade storage
require a trusted host and an exclusive-link-capable local directory.

## Package and dependency controls

The package checks used CPython 3.13.12 and 3.14.3 in fresh external
environments with only core dependencies. The [package matrix](../../development/package_checks.py)
exercised the wheel and source distribution, including cold imports, the
PEP 561 typed consumer, 572 unchanged root exports and both negative call
suites (35 and 6 rejections). Ordinary root import kept evaluation unloaded.
Access through the existing root reached the real scoring operation. No
provider or persistence adapter was needed.

| Local artifact | SHA-256 |
| --- | --- |
| domain_kernel-0.1.0a1-py3-none-any.whl | `5838a5a7201ce8f4090d226b1450c951e603a6039bfbb1807b86c41dd4942b88` |
| domain_kernel-0.1.0a1.tar.gz | `d7573b0b7de70ea4cd82b13cec1e5b4545aa4b413407d7f1b2ae69ef4b691e3a` |
| `git diff --binary e37cec72227b5a8388a66f4800139fcec2527aa3 9e4abca0b17c1866bd5c0cf1a3782b0be7d567d1` | `22dde406027897fc24ca41b9dac43363e4cc837c7ce96df6ba6f50e3573bc177` |

For each version, also export baseline and candidate with `git archive`,
build each with `uv build --offline --no-sources --wheel` and inspect
wheel METADATA. Compare the sorted non-extra Requires-Dist declarations,
then use a new `uv venv --python` per wheel, `uv pip install --offline --python`
and `uv pip list --format json --python` to compare all resolved names and
versions except the SDK. Run the installed consumer with isolated Python
from outside the checkout. This independent fresh resolution uses cached
packages and is separate from the locked CI install.

- Both had the same five core requirements (aiosqlite, pydantic,
  pydantic-settings, python-dotenv and sqlalchemy with asyncio).
  The ten resolved packages matched exactly for each interpreter.
  Wheels included `py.typed` and excluded tests, benchmarks and local files.
- In a disposable third archive only, `uv add --offline --frozen 'packaging>=25'`
  kept the scenario operational while both comparisons rejected the added
  dependency. It introduced packaging 26.4 as the eleventh distribution.
  The project manifest and lockfile did not change.
- A synthetic canary was detected in a deliberately marked local control
  and absent from the wheel contents, tests, consumer examples and workflows.
  This was a fixture check. Dataset custody belongs to #91.

## Historical conventions

No benchmark source or original fixture changed. The
[study scorer](../../benchmarks/procurement_score.py) returned
precision, recall and F1 of 0.0 on empty counts. The new report returned
0/0 and an empty-denominator reason. Both the [procurement regressions](../../tests/unit/tooling/benchmarks/test_procurement_benchmark.py)
and [answer alternatives](../../tests/integration/tooling/benchmarks/test_procurement_answer_alternatives.py)
ran offline with the new suite. This checks the existing study code and
fixtures without re-running a reader or creating a new study result.

## Reproduction

Use an isolated index for the uncommitted revision. From the repository
root with an existing ignored `local/` directory, before any unrelated edits,
the following prints the tree without staging changes in the normal index.

```sh
(
  scratch=$(mktemp -d "$PWD/local/dk89-tree.XXXXXXXX")
  export GIT_INDEX_FILE="$scratch/index"
  git read-tree e37cec72227b5a8388a66f4800139fcec2527aa3
  git add -- src/domain_kernel/evaluation.py \
    src/domain_kernel/_evaluation \
    tests/integration/evaluation \
    tests/unit/evaluation \
    tests/support/scoring.py \
    development/docs.py \
    development/public_api \
    docs/architecture/guarantees-and-verification.md \
    docs/architecture/components-and-ownership.md \
    docs/evidence/dk1-017-scoring-design.md
  git diff --cached --check
  git write-tree
)
```

Run the following checks separately after locked setup. The hook,
documentation and extended modeling runs used distinct uv environments.
The initial area run used the existing provisioned environment. The
network rule below is for macOS. It was applied to the scoring, judgment,
property and procurement tests. The package checks used local archives
and offline resolution. The browser and database checks need local access.

```sh
uv run --locked --offline --no-sync ruff check .
uv run --locked --offline --no-sync ruff format --check .
uv run --locked --offline --no-sync basedpyright
uv run --locked --offline --no-sync pytest -q --tb=short tests/unit/evaluation \
  tests/integration/evaluation \
  tests/unit/tooling/benchmarks/test_procurement_benchmark.py \
  tests/integration/tooling/benchmarks/test_procurement_answer_alternatives.py \
  tests/unit/sdk/public_api \
  tests/unit/shared/architecture \
  tests/unit/tooling/test_docs_reference.py
/usr/bin/sandbox-exec -p '(version 1) (allow default) (deny network*)' uv run --locked --offline --no-sync pytest -q --tb=short tests/unit/evaluation tests/integration/evaluation tests/unit/tooling/benchmarks/test_procurement_benchmark.py tests/integration/tooling/benchmarks/test_procurement_answer_alternatives.py --cov=domain_kernel._evaluation --cov-report=term-missing
/usr/bin/sandbox-exec -p '(version 1) (allow default) (deny network*)' uv run --locked --offline --no-sync pytest -q --tb=short --hypothesis-seed=891728 --hypothesis-show-statistics tests/unit/evaluation/test_scoring.py
uv run --locked --offline --no-sync pytest -q --tb=short -m "not integration"
uv run --locked --offline pre-commit run --all-files
pnpm check:docs
uv build --offline --no-sources --out-dir local/dk89/dist-c5
for version in 3.13 3.14
do
  uv run --locked --offline --no-sync python -m development.package_checks \
    --python "$version" --wheel local/dk89/dist-c5/*.whl \
    --source local/dk89/dist-c5/*.tar.gz --core-only
done
```

For extended verification supply a disposable PostgreSQL DSN via
`DK_TEST_POSTGRES_DSN`, `JAVA_HOME` and a pinned local
`DOMAIN_KERNEL_TOUR_ROBOT_JAR`. The observed run used a private Unix
socket with TCP disabled and removed the temporary cluster on exit.

```sh
uv run --locked --offline --extra ontology --extra postgres --extra linkml \
  python -m pytest -q --tb=short --maxfail=2 \
  tests/integration/modeling tests/unit/modeling tests/unit/shared/domain \
  tests/unit/shared/test_hashing.py tests/unit/tooling/benchmarks/test_procurement_benchmark.py \
  tests/integration/tooling/benchmarks/test_procurement_answer_alternatives.py \
  tests/unit/evaluation tests/integration/evaluation
```

Use a temporary Git index containing the candidate for the all-files hook
while it is uncommitted. The commands above omit local log redirection and
machine-specific paths. The original checkout retains raw temporary logs
under `local/dk89/`. They are outside the tracked evidence.

## Requirement observations

All 113 terminal requirements in the issue revision above are listed once.
The expected values were derived from the synthetic sources and controlled
inputs. The observations summarize the recorded assertions and independent
checks. For storage failures, refusal includes the unchanged file or absent
destination as applicable.

| Requirement | Expected | Observed | Evidence | GE-117 |
| --- | --- | --- | --- | --- |
| REQ-01.1 | whole mapping and no cross-form assembly | Hybrid leaves misses under the pinned form | [support](../../tests/unit/evaluation/test_support.py) | PASSED |
| REQ-01.2 | approved synonym and swapped inverse only | Alias and swapped inverse pass, single reversal fails | [support](../../tests/unit/evaluation/test_support.py) [boundaries](../../tests/unit/evaluation/test_boundaries.py) [orders](../../tests/unit/evaluation/test_scoring.py) | PASSED |
| REQ-01.3.1 | distinct date roles collide | Reusing the promise role fails distinctness | [support](../../tests/unit/evaluation/test_support.py) | PASSED |
| REQ-01.3.2 | two order identities split | Substituting PO 72 fails co-reference | [support](../../tests/unit/evaluation/test_support.py) | PASSED |
| REQ-01.3.3 | hybrid loses complete coverage | Mixed order and event graph incomplete | [support](../../tests/unit/evaluation/test_support.py) | PASSED |
| REQ-01.3.4 | run every prohibition separately | Join, equality, assertion, uncertainty and cardinality counterexamples exercised | [support](../../tests/unit/evaluation/test_support.py) [boundaries](../../tests/unit/evaluation/test_boundaries.py) | PASSED |
| REQ-01.4 | both graphs share three targets | Both orders forms recover 3/3 | [orders](../../tests/unit/evaluation/test_scoring.py) | PASSED |
| REQ-01.5 | unlisted form unavailable until adjudicated | Unknown form lacks agreement until blind resolution | [judgments](../../tests/integration/evaluation/test_judgments.py) | PASSED |
| REQ-01.6 | regrade entire pinned cohort | Missing arm refused, both test rows and all three independent rows recover 3/3 | [judgments](../../tests/integration/evaluation/test_judgments.py) | PASSED |
| REQ-01.7.1 | missing and altered seals refused | Both refused before a verdict, restored payload passes | [judgments](../../tests/integration/evaluation/test_judgments.py) | PASSED |
| REQ-01.7.2 | wrong key, guide or approval refused | Changed association refused, unverified votes excluded | [judgments](../../tests/integration/evaluation/test_judgments.py) [orders](../../tests/unit/evaluation/test_scoring.py) | PASSED |
| REQ-01.8 | wheel and resolved distributions, extra control | Five direct and ten resolved distributions unchanged, added packaging detected | [package](#package-and-dependency-controls) | PASSED |
| REQ-02.1 | repetition never earns another fact | One to five repeated receipts keep 3/3 | [orders](../../tests/unit/evaluation/test_scoring.py) | PASSED |
| REQ-02.2.1 | event precision 3/3 then 3/4 | Three credits over three then four concepts | [orders](../../tests/unit/evaluation/test_scoring.py) [boundaries](../../tests/unit/evaluation/test_boundaries.py) | PASSED |
| REQ-02.2.2 | slots 1 and 3+2 | Concept slots 1/1 vs 3/3, links 0/0 vs 2/2 | [orders](../../tests/unit/evaluation/test_scoring.py) [boundaries](../../tests/unit/evaluation/test_boundaries.py) | PASSED |
| REQ-02.3.1 | denominator rises by one | Each extra receipt increases divisor by one | [orders](../../tests/unit/evaluation/test_scoring.py) | PASSED |
| REQ-02.3.2 | wrong output retained | Wrong link stays in 1/2 precision | [support](../../tests/unit/evaluation/test_support.py) | PASSED |
| REQ-02.4.1 | typed and wire counts agree | Exact pairs survived canonical round trip | [comparison](../../tests/unit/evaluation/test_comparison.py) [orders](../../tests/unit/evaluation/test_scoring.py) | PASSED |
| REQ-02.4.2 | retain selected mapping | Attributes and events retain their selected IDs | [orders](../../tests/unit/evaluation/test_scoring.py) | PASSED |
| REQ-02.4.3 | absent versus empty emissions | Null pair versus measured 0/0 | [comparison](../../tests/unit/evaluation/test_comparison.py) | PASSED |
| REQ-02.4.4 | zero has a reason | Empty union retained an explicit reason | [comparison](../../tests/unit/evaluation/test_comparison.py) | PASSED |
| REQ-02.5 | absent misses every target | 0/3 with all three misses and delivery failure | [comparison](../../tests/unit/evaluation/test_comparison.py) | PASSED |
| REQ-02.6 | shared count unaffected by extras | Additional PO 72 clause leaves 3/3 | [comparison](../../tests/unit/evaluation/test_comparison.py) [boundaries](../../tests/unit/evaluation/test_boundaries.py) | PASSED |
| REQ-02.7 | clause and constraint separate | Two clauses and one constraint measured independently | [support](../../tests/unit/evaluation/test_support.py) | PASSED |
| REQ-02.8 | critical error despite high counts | Wrong join fails with favorable minimum | [policy](../../tests/unit/evaluation/test_policy.py) [boundaries](../../tests/unit/evaluation/test_boundaries.py) | PASSED |
| REQ-03.1.1 | two of three locators valid | 2/3 resolved | [support](../../tests/unit/evaluation/test_support.py) | PASSED |
| REQ-03.1.2 | one of three associations supported | 1/3 supported | [support](../../tests/unit/evaluation/test_support.py) | PASSED |
| REQ-03.2 | mixed group fragments refused | Separate partial groups give no complete claim | [support](../../tests/unit/evaluation/test_support.py) | PASSED |
| REQ-03.3.1 | independent expected markers | A1 and B1 retained as originals | [support](../../tests/unit/evaluation/test_support.py) | PASSED |
| REQ-03.3.2 | drop parsed location | One of two parsed | [support](../../tests/unit/evaluation/test_support.py) [boundaries](../../tests/unit/evaluation/test_boundaries.py) | PASSED |
| REQ-03.3.3 | drop issued location | Other one of two issued | [support](../../tests/unit/evaluation/test_support.py) [boundaries](../../tests/unit/evaluation/test_boundaries.py) | PASSED |
| REQ-03.3.4 | drop selected location | 0/2 when empty, 1/2 for one loss | [support](../../tests/unit/evaluation/test_support.py) [boundaries](../../tests/unit/evaluation/test_boundaries.py) | PASSED |
| REQ-03.4 | complete 0/1 then 1/1 | Adding the compatible role moves 0/1 to 1/1 | [support](../../tests/unit/evaluation/test_support.py) | PASSED |
| REQ-04.1.1 | wrong support | Wrong-role reference cannot complete the group | [support](../../tests/unit/evaluation/test_support.py) | PASSED |
| REQ-04.1.2 | contradict value | Substituted date produces contradiction | [support](../../tests/unit/evaluation/test_support.py) | PASSED |
| REQ-04.1.3 | invent unknown assertion | Extra invented unit retained as fabrication | [comparison](../../tests/unit/evaluation/test_comparison.py) | PASSED |
| REQ-04.1.4 | repeat same receipt | One duplicate diagnostic per additional occurrence | [orders](../../tests/unit/evaluation/test_scoring.py) | PASSED |
| REQ-04.1.5 | collapse roles | Shared date role diagnosed | [support](../../tests/unit/evaluation/test_support.py) | PASSED |
| REQ-04.1.6 | split one order | Different order identity diagnosed | [support](../../tests/unit/evaluation/test_support.py) | PASSED |
| REQ-04.1.7 | link to PO 72 | Wrong endpoint fails and cannot rescue receipt | [support](../../tests/unit/evaluation/test_support.py) | PASSED |
| REQ-04.1.8 | swap meaning | Changed date role flagged | [support](../../tests/unit/evaluation/test_support.py) | PASSED |
| REQ-04.1.9 | substitute date | Changed arrival value flagged | [support](../../tests/unit/evaluation/test_support.py) | PASSED |
| REQ-04.1.10 | change modality | Changed normative force flagged | [support](../../tests/unit/evaluation/test_support.py) | PASSED |
| REQ-04.1.11 | alter exception | Altered exception flagged | [support](../../tests/unit/evaluation/test_support.py) | PASSED |
| REQ-04.1.12 | negative probe fails | Forbidden equality fails | [support](../../tests/unit/evaluation/test_support.py) | PASSED |
| REQ-04.2.1 | one permitted link | One linked item admitted | [support](../../tests/unit/evaluation/test_support.py) [boundaries](../../tests/unit/evaluation/test_boundaries.py) | PASSED |
| REQ-04.2.2 | two-link near miss | Two rejected at maximum one, maximum two fails | [support](../../tests/unit/evaluation/test_support.py) [boundaries](../../tests/unit/evaluation/test_boundaries.py) | PASSED |
| REQ-04.3 | extra excluded from targets | Other receipt leaves shared recall unchanged | [comparison](../../tests/unit/evaluation/test_comparison.py) | PASSED |
| REQ-04.4 | supported extra increases precision credit | One supported clause earns one unit | [comparison](../../tests/unit/evaluation/test_comparison.py) | PASSED |
| REQ-05.1.1 | explicit roster includes absent row | Omitted report refused, missing family retained | [comparison](../../tests/unit/evaluation/test_comparison.py) | PASSED |
| REQ-05.1.2 | retain missed IDs | Three missed IDs retained | [comparison](../../tests/unit/evaluation/test_comparison.py) | PASSED |
| REQ-05.2.1 | 1/2 appropriate | One of two appropriate | [comparison](../../tests/unit/evaluation/test_comparison.py) | PASSED |
| REQ-05.2.2 | 1/3 wrongful | One of three wrongful | [comparison](../../tests/unit/evaluation/test_comparison.py) | PASSED |
| REQ-05.2.3 | 1/2 dual authority or precedence | Both passages detect one of two, approved precedence detects two | [comparison](../../tests/unit/evaluation/test_comparison.py) | PASSED |
| REQ-05.2.4 | 1/2 alerts | Unsupported precedence earns no second alert | [comparison](../../tests/unit/evaluation/test_comparison.py) | PASSED |
| REQ-05.3.1 | 1/3 answered | One wrong among three answered | [comparison](../../tests/unit/evaluation/test_comparison.py) [boundaries](../../tests/unit/evaluation/test_boundaries.py) | PASSED |
| REQ-05.3.2 | one usable family among failures | One usable among two families | [comparison](../../tests/unit/evaluation/test_comparison.py) | PASSED |
| REQ-05.3.3 | measured versus assigned | One observed assignment among two | [comparison](../../tests/unit/evaluation/test_comparison.py) | PASSED |
| REQ-05.4 | separate track rollups | Specialist row cannot alter common figures | [comparison](../../tests/unit/evaluation/test_comparison.py) | PASSED |
| REQ-05.5 | unsupported extraction visible | Missing process retained on failed attempt | [comparison](../../tests/unit/evaluation/test_comparison.py) | PASSED |
| REQ-05.6 | excluded profile row preserved | Outside row recorded, clause divisor unchanged | [comparison](../../tests/unit/evaluation/test_comparison.py) [boundaries](../../tests/unit/evaluation/test_boundaries.py) | PASSED |
| REQ-06.1 | mismatched pairing refused | Incompatible family, profile, allowance and track refused | [comparison](../../tests/unit/evaluation/test_comparison.py) | PASSED |
| REQ-06.2.1 | original falsehood survives | Draft includes invented unit in 1/2 precision | [comparison](../../tests/unit/evaluation/test_comparison.py) | PASSED |
| REQ-06.2.2 | gain on repair | Correction removes falsehood and restores lost target | [comparison](../../tests/unit/evaluation/test_comparison.py) | PASSED |
| REQ-06.2.3 | damage on repair | Repair loses the arrival | [comparison](../../tests/unit/evaluation/test_comparison.py) | PASSED |
| REQ-06.2.4 | review delta | Review restores it | [comparison](../../tests/unit/evaluation/test_comparison.py) | PASSED |
| REQ-06.2.5 | reopen delta | Reopening loses it again | [comparison](../../tests/unit/evaluation/test_comparison.py) | PASSED |
| REQ-06.2.6 | unobserved stage explicit | Pending stage unknown, no invented gain | [comparison](../../tests/unit/evaluation/test_comparison.py) | PASSED |
| REQ-06.3.1 | eight elapsed minutes | 480000 ms observed | [comparison](../../tests/unit/evaluation/test_comparison.py) | PASSED |
| REQ-06.3.2 | recorded tokens | 50 tokens plus unknown failed usage | [comparison](../../tests/unit/evaluation/test_comparison.py) | PASSED |
| REQ-06.3.3 | separate currency totals | 107 EUR micros, separate currency basis | [comparison](../../tests/unit/evaluation/test_comparison.py) [boundaries](../../tests/unit/evaluation/test_boundaries.py) | PASSED |
| REQ-06.3.4 | known cache use | Four cached tokens | [comparison](../../tests/unit/evaluation/test_comparison.py) | PASSED |
| REQ-06.3.5 | failed attempt expense | Seven EUR micros on failure | [comparison](../../tests/unit/evaluation/test_comparison.py) | PASSED |
| REQ-06.3.6 | five active minutes | 480000 minus 180000 gives 300000 ms | [comparison](../../tests/unit/evaluation/test_comparison.py) | PASSED |
| REQ-06.3.7 | six active per usable | Additional failed minute gives 6/1 | [comparison](../../tests/unit/evaluation/test_comparison.py) [boundaries](../../tests/unit/evaluation/test_boundaries.py) | PASSED |
| REQ-06.3.8 | failed attempt retained | Failed blind ID and timeout preserved | [comparison](../../tests/unit/evaluation/test_comparison.py) | PASSED |
| REQ-06.4 | replay contributes zero trials | Independent count stays one | [comparison](../../tests/unit/evaluation/test_comparison.py) | PASSED |
| REQ-06.5.1 | extras, inverse and duplicates | Duplicate clause and inverse leave the supported set unchanged | [comparison](../../tests/unit/evaluation/test_comparison.py) | PASSED |
| REQ-06.5.2 | 3/4 intersection over union | Three common over four distinct | [comparison](../../tests/unit/evaluation/test_comparison.py) | PASSED |
| REQ-06.5.3 | 0/0 undefined | Known 0/0, empty versus complete 0/3 | [comparison](../../tests/unit/evaluation/test_comparison.py) | PASSED |
| REQ-06.5.4 | missing or novel unknown | Both counts absent for missing or unaligned output | [comparison](../../tests/unit/evaluation/test_comparison.py) [boundaries](../../tests/unit/evaluation/test_boundaries.py) | PASSED |
| REQ-06.5.5 | typed and JSON counts | JSON and reopened typed pair agree | [comparison](../../tests/unit/evaluation/test_comparison.py) | PASSED |
| REQ-06.5.6 | 1/1 with two half recalls | Shared omission yields 1/1 agreement with 1/2 recovery each | [comparison](../../tests/unit/evaluation/test_comparison.py) | PASSED |
| REQ-06.6 | critical change independent of agreement | Critical loss retained separately | [comparison](../../tests/unit/evaluation/test_comparison.py) | PASSED |
| REQ-07.1.1 | wrong digest and open shape refused | Digest mismatch and extra field refused | [judgments](../../tests/integration/evaluation/test_judgments.py) | PASSED |
| REQ-07.1.2 | changed blind output refused | Changing only blind ID refused | [judgments](../../tests/integration/evaluation/test_judgments.py) | PASSED |
| REQ-07.1.3 | vary every binding on write | Stale rehashed bindings refused | [judgments](../../tests/integration/evaluation/test_judgments.py) | PASSED |
| REQ-07.1.4 | deny same file on read | Unchanged bytes denied by host | [judgments](../../tests/integration/evaluation/test_judgments.py) | PASSED |
| REQ-07.1.5 | revoke grant at final publication | True then false leaves no destination | [judgments](../../tests/integration/evaluation/test_judgments.py) | PASSED |
| REQ-07.2.1 | read stale duplicate incomplete set | Invalid sets never verified | [judgments](../../tests/integration/evaluation/test_judgments.py) | PASSED |
| REQ-07.2.2 | write same invalid variants | Invalid sets never published | [judgments](../../tests/integration/evaluation/test_judgments.py) | PASSED |
| REQ-07.3 | exclusive destination | Occupied path remains byte-identical | [judgments](../../tests/integration/evaluation/test_judgments.py) | PASSED |
| REQ-07.4 | concurrent and interrupted recoveries | One winner, absent before link and verifiable after | [judgments](../../tests/integration/evaluation/test_judgments.py) | PASSED |
| REQ-07.5 | inspect serialized strategy request | Reader bytes lack private grading material | [judgments](../../tests/integration/evaluation/test_judgments.py) | PASSED |
| REQ-08.1.1 | blinded protected surrogate | Synthetic protected review checked by host | [judgments](../../tests/integration/evaluation/test_judgments.py) | PASSED |
| REQ-08.1.2 | two distinct threshold reviewers | Two graders required for date threshold | [judgments](../../tests/integration/evaluation/test_judgments.py) | PASSED |
| REQ-08.2.1 | reject reused adjudicator | Reused reviewer or alias refused | [judgments](../../tests/integration/evaluation/test_judgments.py) | PASSED |
| REQ-08.2.2 | wrong dispute digests | Wrong vote digest refused | [judgments](../../tests/integration/evaluation/test_judgments.py) | PASSED |
| REQ-08.3.1 | new child with exact parent | Changed adjudication linked to original set | [judgments](../../tests/integration/evaluation/test_judgments.py) | PASSED |
| REQ-08.3.2 | unchanged earlier pair of votes | Original file and first votes retained | [judgments](../../tests/integration/evaluation/test_judgments.py) | PASSED |
| REQ-08.3.3 | reopen both historical scores | 3/3 and 2/3 grades reproduced byte-for-byte | [judgments](../../tests/integration/evaluation/test_judgments.py) | PASSED |
| REQ-09.1 | threshold and tolerance boundary | 7500 bps meets 7510 minus 10, fails 7511 minus 10 | [policy](../../tests/unit/evaluation/test_policy.py) | PASSED |
| REQ-09.2 | no policy yields no verdict | Absent or empty thresholds return no verdict | [policy](../../tests/unit/evaluation/test_policy.py) | PASSED |
| REQ-09.3.1 | external metric cannot affect veto | Exported metric has no decision input | [policy](../../tests/unit/evaluation/test_policy.py) | PASSED |
| REQ-09.3.2 | advisory change ignored | Opposite advisory labels leave veto intact | [policy](../../tests/unit/evaluation/test_policy.py) | PASSED |
| REQ-09.4 | incomplete unless known failure | Pending evidence incomplete, known wrong join fails | [policy](../../tests/unit/evaluation/test_policy.py) | PASSED |
| REQ-09.5.1 | twice offline with unchanged inputs | No reader or network invocation, file timestamp unchanged | [judgments](../../tests/integration/evaluation/test_judgments.py) | PASSED |
| REQ-09.5.2 | lazy import and consumer | Installed scenario reached the declared primary operation | [package](#package-and-dependency-controls) | PASSED |
| REQ-09.6 | inverse and historical zero regressions | Original inverse controls and all-zero metrics passed | [history](#historical-conventions) | PASSED |
| REQ-09.7.1 | no aggregate field | No quality score field | [policy](../../tests/unit/evaluation/test_policy.py) | PASSED |
| REQ-09.7.2 | no plugin method | No metric registration operation | [policy](../../tests/unit/evaluation/test_policy.py) | PASSED |
| REQ-09.8 | fresh hash after caller mutation | Independent SHA-256 agrees after threshold and veto mutation | [policy](../../tests/unit/evaluation/test_policy.py) | PASSED |
| REQ-09.9 | linked development change, frozen protected refusal | Linked development fail retained prior pass, protected change refused | [policy](../../tests/unit/evaluation/test_policy.py) | PASSED |
