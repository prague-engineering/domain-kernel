---
schema_version: 1
id: dk1-017-scoring-design-2026-12-28
type: design
created_at: "2026-12-28T01:50:00Z"
producer:
  skill: technical-design
subject:
  work_id: DK1-017
  base_revision: e37cec72227b5a8388a66f4800139fcec2527aa3
  workspace_state: clean
tags: [evaluation, scoring, design]
references:
  - {kind: issue, ref: "https://github.com/prague-engineering/domain-kernel/issues/89"}
evidence:
  - {kind: prerequisite, ref: docs/evidence/dk1-016-evaluation-cases.md}
---

# DK1-017 offline scoring design

## Decision and baseline

Implement a pure, fixed scorer for sealed saved observations using the private case key and an independently approved interpretation. Store grades at a separate, host-authorized file boundary. The owner supplies observations, selection and thresholds. No SDK call chooses a reader, performs extraction, authorizes itself or rewrites history.

[Issue 89](https://github.com/prague-engineering/domain-kernel/issues/89) at 2026-12-26T15:06:54Z has body SHA-256 `aff570a3e8f27dc0f70b28ba07811bd5bf33de3c018d46a9c3cebfc8069ad0b1`. Work starts on `feat/89-evaluation-scoring` at fetched main `e37cec72227b5a8388a66f4800139fcec2527aa3`. [PR 158](https://github.com/prague-engineering/domain-kernel/pull/158) integrated [#88](https://github.com/prague-engineering/domain-kernel/issues/88) with tree `070a471d56bb86b4109d54019d8a71aa7ce1e2a6`. The [original record](dk1-016-evaluation-cases.md), corrected review and acceptance at `aa58b7cc7b308b6cc30c686d10ac3cc05f6a76e8` in the PR and [main CI](https://github.com/prague-engineering/domain-kernel/actions/runs/52195719857) establish the prerequisite. The maintainer authorized local development and independent verification only.

## Product understanding and developer experience

A buyer needs the order identity and two meanings for the dates. Today `EvaluationCase.prepare` freezes the reader projection. `Expectations.bind` verifies passages. `EmissionInventory` knows counts by definition kind but cannot say which assertions survived a repair. The procurement study has study-specific assignment and empty-fraction conventions. Adapting its tally would silently change old results and still miss unsupported duplicates.

Proposed consumer code uses the [existing synthetic case](../../development/public_api/consumers/evaluation.py) and saved data held by a grading host. Host variables below are independent inputs. Their construction belongs in a runnable installed example. The reader receives only `prepared.input`.

```python
from domain_kernel import evaluation as ev

prepared = await order_case().prepare(bindings=host_sources)
key = answers(prepared=prepared).bind(case=prepared)
manifest = key.manifest(case=prepared)
arrival = ev.Fact(subject="PO 27", role="arrival", value="15 May")
attribute = ev.Claim(part="received_date", fact=arrival, citations=receipt_refs)
event = ev.Claim(part="date", fact=arrival, citations=receipt_refs)

attributes = ev.score(task=attribute_task, observation=saved_attributes)
events = ev.score(task=event_task, observation=saved_events)
agreement = ev.compare_reports(before=attributes, after=events)
assert attributes.recall == events.recall == ev.Ratio(numerator=3, denominator=3)
```

An attribute belongs to the order concept. The event belongs to a receipt concept joined to that order. The promise similarly carries 12 May. The order number requires evidence from both files. The approved tasks pin the same meaning, different structural assignments and each output's own bytes.

| Saved input | Observable result |
| --- | --- |
| Single order concept with three parts | Shared 3/3, concept precision and slot recall 1/1, relationships 0/0 undefined |
| Order, promise, receipt and two links | Shared 3/3, concepts 3/3 and links 2/2 on both measures |
| Repeat receipt concept | Shared 3/3, concepts 3/4 precision and 3/3 slots, duplicate identified |
| Point receipt at PO 72 | Failed join and veto, missing required association, no rescue by quoted dates |
| Omit the arrival part on the order | Shared 2/3 and named miss, incomplete concept |
| Explicit abstention with zero positives | Positive recall undefined with 0/0, evaluate abstention separately |
| Both return only the promised date on a two-date task | Agreement 1/1, each recovers 1/2, both retain the omission |
| Approval corrected to reject an unsupported interpretation | New judgment and report with parent digests, prior grade still reproducible |

```python
original = ev.Judgments.read(path=first_path, expected_digest=first_hash, task=task, authority=host)
earlier = ev.score(task=task, observation=saved, judgments=original)
verified = correction.write(
    path=next_path, expected_digest=next_hash, task=task, authority=host, parent=original
)
later = ev.score(task=task, observation=saved, judgments=verified, previous=earlier)
assert earlier.serialize() == ev.score(task=task, observation=saved, judgments=original).serialize()
```

## System design

```text
case.prepare -> ExecutionInput --------------------> external reader
       |                                                   |
       v                                                   v
prepared + bound expectations + private rules       sealed observations
       |                                                   |
       +--> trusted assignment + grant --> judgments       |
                   |                           |           |
                   +-------------------------- score <-----+
                                                 |
                                      immutable report
                                         /         \
                                stage/pair       roster totals
```

The custodian owns blind tokens, seals and scope. Data travels inward as values. Only storage consults the injected authority or filesystem. A hash binds bytes to a trusted expectation. It cannot certify who approved those bytes. Separate the trusted assignment from observed fields. Check supplied input, output, guide and key identities before counting, even on a replay. Retain the complete policy or express absence. No defaults from [#90](https://github.com/prague-engineering/domain-kernel/issues/90), including its 95% rule. That issue owns running, scheduling, replay and pairing runs. [#91](https://github.com/prague-engineering/domain-kernel/issues/91) manages datasets, [#93](https://github.com/prague-engineering/domain-kernel/issues/93) qualification and [#104](https://github.com/prague-engineering/domain-kernel/issues/104) baseline diagnostics. None should require adapting the study scorer. Keep wire 2.0 intact.

## Program design

Following the [HumanLayer workflow](https://docs.humanlayer.com/explanation/workflow-phases), the following gives a reviewable call structure, data flows and boundaries before implementation. Paths below are relative to `src/domain_kernel/_evaluation`. Names describe the proposed interfaces. The final typed consumer and manifest will capture any implementation refinements.

| Module | Ownership and dependencies |
| --- | --- |
| `domain/observations.py` | Closed values Fact, Claim, Citation, Emission, Observation, stage, scope and telemetry. Uses #88 identifiers, Delivery, Locator and SDK definition bodies. |
| `domain/grading.py` | Approved interpretation, aliases, endpoints, question eligibility, decision targets and private mapping. Depends on observables and alternatives. |
| `domain/alignment.py` and `domain/support.py` | Pure claim, graph and proof checks. Reuse typed normalization, pinned passage coordinates and approved groups. Return component outcomes before counting. |
| `domain/results.py` and `domain/policy.py` | Immutable count pairs, errors, checks, policy thresholds, fixed verdicts. Depend on value types and #88 codec. |
| `application/scoring.py` | Bind case, key, guide, selected assignment and output seal. Verify required decisions, build one report. |
| `application/comparison.py` and `application/summary.py` | Pure pair and explicit roster reductions. No implicit trial creation or stage substitution. |
| `domain/decisions.py` and `infrastructure/judgments.py` | Closed vote records, exact dispute references, validation and grant protocol. Exclusive publication and digest reconciliation at file boundary. |
| `../evaluation.py` | Explicit public values and functions via the existing lazy import. Internal modules import owners directly. |

```python
def score(
    *,
    task: ScoringTask,
    observation: Observation,
    judgments: Judgments | None = None,
    policy: Policy | None = None,
    previous: Report | None = None,
) -> Report: ...
def compare_reports(*, before: Report, after: Report) -> Comparison: ...
def summarize(*, assigned: Sequence[Seal], reports: Sequence[Report]) -> Summary: ...
```

1. **Identity.** Check ScoringManifest against PreparedCase and BoundExpectations. Combine the exact assignment with the approved private guide. Use the single selected Alternative throughout. Each observed ID has one binding. Match slot role and kind before comparing canonical subject, role, value, qualifications and time. Only declared synonyms can collapse. Require inverse name and swapped references to actual endpoints. Check different parts and common referents against the entire observation. Compare typed bodies through the existing whole-graph normalizer. Preserve significant order. No greedy maximization or linguistic inference.
2. **Recovery.** Index required assignments by observable and by slot. A recovered fact needs all its parts and sufficient evidence. A slot needs all required parts on one legal emission. Preserve partial shared recovery even if a composite slot fails. Reject hybrids as complete representations. Track extras against independently accepted meanings and evidence. Keep atomic clauses and constraints distinct from definition kinds.
3. **Emissions.** Retain each occurrence under its local ID. Canonicalize only for distinct credit. Use full observed count for each kind, including wrong and repeated units. Report duplicate diagnostics even for failed units. Correct extras enter precision and agreement only.
4. **Evidence.** Resolve each submitted locator including pin, capture and span. Independently count supported role-specific claim links. Intersect supported members within one claim and one compatible group. Compare parsed, issued and selected markers separately to frozen original coordinates. Never assemble support from different claims or alternatives.
5. **Integrity.** Keep typed errors with affected IDs and severity. Check all #88 consumer probes, including explicit uncertainty, prohibition and equality controls. Compare observed hard limits to conforming and near-miss counts. Keep failed critical checks in their own inventory. A human decision cannot turn an incorrect endpoint into a correct one.
6. **Missingness.** Ratio stores exact integers, with a reason for measured zero denominator or unknown counts. Missing required delivery misses all targets. An unavailable intermediate stage has no fabricated grade. Keep a row for each assigned family, including unsupported typed extraction and out-of-profile observations. Use independent question denominators. A conflict requires evidence from both authorities or approved precedence.
7. **Stages.** Save parsed, draft, admitted, repaired, pending, reviewed and reopened separately. Compare the supplied pair by exact report IDs. Return recovered and lost IDs, error changes and critical flips. Inspect each linked inventory to compare emissions. Preserve the earlier inventory. No silent substitution for an unobserved stage.
8. **Agreement.** Require compatible case, input, family, track, questions, profile, allowance and grading semantics. Build distinct supported sets per observation, including extras. Compute intersection and union without joint absences. Distinguish two observed empty sets from either side unknown.
9. **Resources.** Retain measured timing, pauses, tokens, cache and cost by currency with contributing and missing IDs. Sum active review time including failures over usable cases. Group by track and comparable scope. Identify trial and replay separately.
10. **Authority.** Bind each vote to its exact blind assignment, stage, scope, source, observable, witness, alternative, scorer and rubric. Validate required rows, canonical bytes and expected digest at both boundaries. Host checks current grant and independent identity. Recheck after staging complete bytes and immediately before exclusive hard link. No replace or automatic retry. On interruption reopen separately against the expected digest.
11. **Adjudication.** Require independent blinded review on protected work. Consequential, ambiguous and threshold-changing labels need two independent first votes. Resolve disagreement through a third qualified principal referencing both exact decisions. Keep originals. Corrections link to the earlier set and report. An unlisted mapping stays unresolved. Accept revision only after blind review and require a common revised rubric across the entire supplied cohort. Custodian supplies the roster.
12. **Verdict.** Freeze input collections, compare thresholds using integer cross multiplication and explicit tolerance, preserve policy version and digest. Known failure wins over incomplete, then pass. No thresholds means measurements only. No custom scorer, registry or advisory input can change that path. Reject changed protected policy. Link permitted development rescoring to prior report.
13. **Wire.** Keyword-only frozen records, owned sequences, strict #88 canonical JSON and ContentHash. Reject stale, duplicate, noncanonical and invalid input with value errors, denied grants with permission errors and publication collisions with file errors. Recompute digest on read and scoring. No new dependency or public root.
14. **History.** Leave `benchmarks/procurement_score.py` and its study format unchanged. Exercise original inverse and empty denominator behavior alongside the new path.

## Implementation sequence

Each row finishes only after the indicated independent observations match. Run focused tests red before changing behavior. Commands below use `uv run --locked`. The table that follows identifies each leaf's slice.

| Slice | Depends on | Change and observable exit | Check |
| --- | --- | --- | --- |
| A | #88 | Seal, mapping, recovery and distinct counts for REQ-01/02 | `pytest -k scoring` with orders, typed graphs and generated permutations |
| B | A | REQ-03/04 evidence, probes, bounds and errors | `pytest -k support` plus handwritten falsehoods |
| C | A,B | REQ-05/06 eligibility, questions, missingness, stage differences, effort and agreement | `pytest -k comparison` with fixed rosters and clocks |
| D | A,B | REQ-07/08 and revised mappings for REQ-01 | `pytest -k judgment` under denied egress with fault injection |
| E | A–D | REQ-09 immutable policy, pure replay and history | `pytest -k policy` with independent digest and verdict calculations |
| F | A–E | SDK manifest, maintained contract, integration, historical and dependency controls | Ruff, BasedPyright, pre-commit, unit and relevant integration suites, clean wheel installs on 3.13 and 3.14 |
| G | F | Independent diff review and independent acceptance | Pin a content snapshot, retain findings, correct and repeat both on the final candidate |

## Verification and traceability

Unit vectors establish counts without invoking a reader. Hypothesis varies occurrence IDs, order, duplicate counts and legal alternatives. Integration covers files, revocation, contention, interruptions, installed packages and the historical study. Each AC inherits all leaves for its groups under the issue's crosswalk. AC-08 spans every row.

| AC | Slices | Independent reference and negative control |
| --- | --- | --- |
| 01 | A,B,D | Hand-map the two orders encodings and inverse, reverse one side only, mix incomplete graphs and introduce an undeclared form. Compare all arms again. |
| 02 | B | Three citations give 2/3 resolving, 1/3 supporting and 0/1 complete. Add one compatible part for 1/1. Remove markers separately. |
| 03 | A–C | Count all error kinds, one versus two links, two conflicts, five questions, empty and missing outputs. |
| 04 | C | Check inventories across stages, Jaccard 3/4, 1/1, 0/3, 0/0 and unknown, 8−3+1 minutes and replay exclusion. |
| 05 | D | Same malformed and stale sets on read and write, withdraw initial and correction grants between checks. Inspect destination and reader. |
| 06 | D,E | Concurrent and interrupted writes, exact disagreement, threshold reviewers and protected surrogate. Reproduce both versions. |
| 07 | E | Compute digest outside SDK, mutate original thresholds, cross tolerance, try to override failures, enforce protected freeze. |
| 08 | F,G | Compare wheel and resolved closure with main, install a disposable dependency control, run installed consumer, inspect lazy exports, original scorer and unchanged input bytes. |

| Requirement | Slice | Verification objective |
| --- | --- | --- |
| REQ-01.1 | A | whole mapping; no cross-form assembly |
| REQ-01.2 | A | approved synonym and swapped inverse only |
| REQ-01.3.1 | A | distinct date roles collide |
| REQ-01.3.2 | A | two order identities split |
| REQ-01.3.3 | A | hybrid loses complete coverage |
| REQ-01.3.4 | A | run every prohibition separately |
| REQ-01.4 | A | both graphs share three targets |
| REQ-01.5 | D | unlisted form unavailable until adjudicated |
| REQ-01.6 | D | regrade entire pinned cohort |
| REQ-01.7.1 | A | missing and altered seals refused |
| REQ-01.7.2 | A | wrong key, guide or approval refused |
| REQ-01.8 | F | wheel and resolved distributions, extra control |
| REQ-02.1 | A | repetition never earns another fact |
| REQ-02.2.1 | A | event precision 3/3 then 3/4 |
| REQ-02.2.2 | A | slots 1 and 3+2 |
| REQ-02.3.1 | A | denominator rises by one |
| REQ-02.3.2 | A | wrong output retained |
| REQ-02.4.1 | A | typed and wire counts agree |
| REQ-02.4.2 | A | retain selected mapping |
| REQ-02.4.3 | A | absent versus empty emissions |
| REQ-02.4.4 | A | zero has a reason |
| REQ-02.5 | A | absent misses every target |
| REQ-02.6 | A | shared count unaffected by extras |
| REQ-02.7 | A | clause and constraint separate |
| REQ-02.8 | E | critical error despite high counts |
| REQ-03.1.1 | B | two of three locators valid |
| REQ-03.1.2 | B | one of three associations supported |
| REQ-03.2 | B | mixed group fragments refused |
| REQ-03.3.1 | B | independent expected markers |
| REQ-03.3.2 | B | drop parsed location |
| REQ-03.3.3 | B | drop issued location |
| REQ-03.3.4 | B | drop selected location |
| REQ-03.4 | B | complete 0/1 then 1/1 |
| REQ-04.1.1 | B | wrong support |
| REQ-04.1.2 | B | contradict value |
| REQ-04.1.3 | B | invent unknown assertion |
| REQ-04.1.4 | B | repeat same receipt |
| REQ-04.1.5 | B | collapse roles |
| REQ-04.1.6 | B | split one order |
| REQ-04.1.7 | B | link to PO 72 |
| REQ-04.1.8 | B | swap meaning |
| REQ-04.1.9 | B | substitute date |
| REQ-04.1.10 | B | change modality |
| REQ-04.1.11 | B | alter exception |
| REQ-04.1.12 | B | negative probe fails |
| REQ-04.2.1 | B | one permitted link |
| REQ-04.2.2 | B | two-link near miss |
| REQ-04.3 | B | extra excluded from targets |
| REQ-04.4 | B | supported extra increases precision credit |
| REQ-05.1.1 | C | explicit roster includes absent row |
| REQ-05.1.2 | C | retain missed IDs |
| REQ-05.2.1 | C | 1/2 appropriate |
| REQ-05.2.2 | C | 1/3 wrongful |
| REQ-05.2.3 | C | 1/2 dual authority or precedence |
| REQ-05.2.4 | C | 1/2 alerts |
| REQ-05.3.1 | C | 1/3 answered |
| REQ-05.3.2 | C | one usable family among failures |
| REQ-05.3.3 | C | measured versus assigned |
| REQ-05.4 | C | separate track rollups |
| REQ-05.5 | C | unsupported extraction visible |
| REQ-05.6 | C | excluded profile row preserved |
| REQ-06.1 | C | mismatched pairing refused |
| REQ-06.2.1 | C | original falsehood survives |
| REQ-06.2.2 | C | gain on repair |
| REQ-06.2.3 | C | damage on repair |
| REQ-06.2.4 | C | review delta |
| REQ-06.2.5 | C | reopen delta |
| REQ-06.2.6 | C | unobserved stage explicit |
| REQ-06.3.1 | C | eight elapsed minutes |
| REQ-06.3.2 | C | recorded tokens |
| REQ-06.3.3 | C | separate currency totals |
| REQ-06.3.4 | C | known cache use |
| REQ-06.3.5 | C | failed attempt expense |
| REQ-06.3.6 | C | five active minutes |
| REQ-06.3.7 | C | six active per usable |
| REQ-06.3.8 | C | failed attempt retained |
| REQ-06.4 | C | replay contributes zero trials |
| REQ-06.5.1 | C | extras, inverse and duplicates |
| REQ-06.5.2 | C | 3/4 intersection over union |
| REQ-06.5.3 | C | 0/0 undefined |
| REQ-06.5.4 | C | missing or novel unknown |
| REQ-06.5.5 | C | typed and JSON counts |
| REQ-06.5.6 | C | 1/1 with two half recalls |
| REQ-06.6 | C | critical change independent of agreement |
| REQ-07.1.1 | D | wrong digest and open shape refused |
| REQ-07.1.2 | D | changed blind output refused |
| REQ-07.1.3 | D | vary every binding on write |
| REQ-07.1.4 | D | deny same file on read |
| REQ-07.1.5 | D | revoke grant at final publication |
| REQ-07.2.1 | D | read stale duplicate incomplete set |
| REQ-07.2.2 | D | write same invalid variants |
| REQ-07.3 | D | exclusive destination |
| REQ-07.4 | D | concurrent and interrupted recoveries |
| REQ-07.5 | D | inspect serialized strategy request |
| REQ-08.1.1 | D | blinded protected surrogate |
| REQ-08.1.2 | D | two distinct threshold reviewers |
| REQ-08.2.1 | D | reject reused adjudicator |
| REQ-08.2.2 | D | wrong dispute digests |
| REQ-08.3.1 | D | new child with exact parent |
| REQ-08.3.2 | D | unchanged earlier pair of votes |
| REQ-08.3.3 | D | reopen both historical scores |
| REQ-09.1 | E | threshold and tolerance boundary |
| REQ-09.2 | E | no policy yields no verdict |
| REQ-09.3.1 | E | external metric cannot affect veto |
| REQ-09.3.2 | E | advisory change ignored |
| REQ-09.4 | E | incomplete unless known failure |
| REQ-09.5.1 | E | twice offline with unchanged inputs |
| REQ-09.5.2 | F | lazy import and consumer |
| REQ-09.6 | F | inverse and historical zero regressions |
| REQ-09.7.1 | E | no aggregate field |
| REQ-09.7.2 | E | no plugin method |
| REQ-09.8 | E | fresh hash after caller mutation |
| REQ-09.9 | E | linked development change, frozen protected refusal |

## Implementation refinements

The public saved-report operation is `compare_reports` to leave the planned execution journey available. Composition lives in `api/scoring.py` so application modules have no infrastructure imports. `DecisionSet` owns the portable bytes and `Judgments(record=...)` owns verified read and publication. Use the value returned by `write` or `read` for grading. `Guide.details` allows per-kind measurement of rule slots. See the [maintained contract](../architecture/guarantees-and-verification.md#grading-saved-observations) and the [consumer](../../development/public_api/consumers/evaluation.py) for the final names.

A typed occurrence is checked as the root of its own dependency graph. This keeps competing copies in the inventory and confines a missing dependency to affected bindings. The same canonical direction drives bounds and endpoint checks. Scoring issues carry their origin and, where known, the precise question. A shared record can answer multiple questions without transferring a failed claim between them. Effort retains raw active milliseconds and usable case count, even for fractional minutes.

## Critical design review

The dangerous shortcut is to accept a reader's statement that it matched a slot or satisfied a witness. Use raw roles, endpoints and coordinates against approved data. A set of triples alone loses occurrence counts, while row joins multiply a fact supported by two records. Test both. A hybrid can appear complete if each kind chooses its own optimum. Pin the choice once. A trusted filename, an asserted hash or a single grant at open time cannot prevent substituted content or revoked publication. Exercise those failures independently.

Keep the cost of this precision visible. A maintainer has to supply subject bindings, witnesses and inverse direction where ordinary prose does not define executable semantics. The scorer cannot infer entailment from free text. Host trust and exclusive filesystem creation are explicit integration requirements. A hosted database, metric plugins, fuzzy matching, an automatic judge and a global weighted score add ambiguity without helping these checks. Restrict changes to evaluation, owner tests, public API checks and the contract. The verification record will distinguish measured results from this design.
