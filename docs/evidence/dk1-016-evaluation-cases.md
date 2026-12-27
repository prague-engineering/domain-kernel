---
schema_version: 1
id: dk1-016-evaluation-cases-2026-12-27
type: verification
created_at: "2026-12-27T19:51:00Z"
producer:
  skill: domain-kernel-testing
subject:
  work_id: DK1-016
  base_revision: b8ef59d04531cc7bcc514870edd04b92593b030d
  workspace_state: dirty
  change_reference: "sha256:9f57fcc78c8ba0e0821a44747c0acf59ea35b4144f587b6edf9c410236940855"
tags: [evaluation, evidence, public-api]
references:
  - {kind: issue, ref: "https://github.com/prague-engineering/domain-kernel/issues/88"}
evidence:
  - {kind: contract, ref: docs/architecture/guarantees-and-verification.md}
  - {kind: consumer, ref: development/public_api/consumers/evaluation.py}
  - {kind: test, ref: tests/unit/evaluation}
  - {kind: inventory, ref: tests/unit/evaluation/vectors/manifest.json}
---

# DK1-016 evaluation case verification

[Issue #88](https://github.com/prague-engineering/domain-kernel/issues/88)
had no mandatory predecessor. GitHub main and the initial clean checkout
matched the base above. The implementation and acceptance target is Git tree
`412b90324012c2fc9b45146206e60533af34e002` before this record. Reproduce the change
reference from the implementation commit, excluding the evidence directory.

```sh
git diff --full-index --binary --no-color --no-renames b8ef59d04531cc7bcc514870edd04b92593b030d 584d786cff58bb527dd02f1444bca59617435a83 -- . ':(exclude)docs/evidence/**' | shasum -a 256
```

## Temporary Pillow disposition for PR #158

On 27 December 2026 the maintainer approved a separate exception for
[#158](https://github.com/prague-engineering/domain-kernel/pull/158) after the
[locked audit](https://github.com/prague-engineering/domain-kernel/actions/runs/52163168764/job/161300628082)
failed on [GHSA-rr9w-vmjp-9cg9](https://github.com/advisories/GHSA-rr9w-vmjp-9cg9).
The [reviewed OSV record](https://osv.dev/vulnerability/GHSA-rr9w-vmjp-9cg9)
listed no fix and [PyPI](https://pypi.org/project/pillow/) still listed
13.0.0 as the latest release. Controlled CI inputs allow verification to
continue while the risk of a process crash in ImageMath remains.

The [audit script](../../development/audit_locked.sh) limits approval to SDK
0.1.0a1 on the same-repository branch `feat/88-evaluation-cases` in PR #158
against `main` at `b8ef59d04531cc7bcc514870edd04b92593b030d` and the first
CI attempt on its confirmed merge from that base. All other runs stay strict.
The [installation checks](../../development/consumer_install/pillow.py) require
the audit output and matching revision. Only transitive Pillow 13.0.0 in the
six approved document profiles qualifies. Reports retain the finding.

The [scope tests](../../tests/unit/tooling/test_pillow_exception.py) cover
approval and refusal. All other findings still block. The seven-day cooldown
is unchanged. Missing evidence, a changed advisory, a new release or
7 January 2027 at 00:00 UTC ends the exception, whichever comes first.
Remove it and repeat both audits when ordinary enforcement resumes.
This amendment leaves the original acceptance results below unchanged.

## Independent review

**FAILED on `6442aa9d975ae724fbc1c4266e6b227040c1f115`.** Independent
installed probes showed that permuting rule constraints, field constraints
or assigned roles changed the key. An empty evidence list retained by a
restored role could mutate a bound key. The adverse output fixtures used
counts that could conceal swapped roles or a wrong join.

**PASSED on `412b90324012c2fc9b45146206e60533af34e002`.** A separate reviewer inspected
all 38 changed files against the base, reviewed the corrective diff and
repeated the original probes. Typed body snapshots now detach restored
parts. Nested unordered declarations and generated local IDs normalize
consistently. Composite key fields and decision rows retain order. The
[adverse vectors](../../tests/unit/evaluation/test_alternatives.py)
identify fields, event endpoints, actual counts and hand-assigned obligations
for each example. No finding remained open.

## Independent acceptance

**PASSED on the corrected tree.** The same independent reviewer ran 321
focused tests from a Git archive with Hypothesis seed 8816. Independent
consumer and refusal probes passed strict BasedPyright and ran outside
the checkout with fresh offline installs on CPython 3.13.12 and 3.14.3.
Both matched the 38 declared namespace exports, the manual import check,
the primary operation and the fixed orders-07 vectors.

The reviewer also used a separate glossary containing “12 May”. Both
grading revisions produced request SHA-256
`418840afe704c2655a3d6eba9872084e74d5c315f4d02b6b21b20ea83489536d`.
The corresponding private digests were
`ceb162f9f0d63ad7f52b99a69ebff844e6b7054dc52aee0f1fdb59a19c2f215f`
and `b0498faaa74adbce1de024bf6b1e5630df30180e506a7a36b5328849515c222b`.
Mixed grants in either order, wrong returned bytes, identical passages,
capture and record changes, nested unknown fields, ancestry conflicts
and occupied identities were independently exercised.

## Development reference

The [case](../../tests/unit/evaluation/vectors/case.json),
[input](../../tests/unit/evaluation/vectors/input.json),
[private development key](../../tests/unit/evaluation/vectors/key.json)
and [manifest](../../tests/unit/evaluation/vectors/manifest.json) are
independently authored synthetic references. Strip the file's final LF
before comparison. The oracle uses compact sorted JSON and standard-library
SHA-256. Source a has 34 characters. Source b has 49 with one LF. Spans
are [0,34), [0,24) and [25,49). Only the first two jointly justify PO 27.

The [marker test](../../tests/unit/evaluation/test_cases.py) seeds
`PRIVATE-ANSWER`, `PRIVATE-MAPPING`, `PRIVATE-SELECTION`, `PRIVATE-FORBIDDEN`,
`PRIVATE-RUBRIC`, `PRIVATE-METADATA` and private paths. The recording host
holds a separate credential marker. Neither a real provider nor a live
strategy ran. Scoring belongs to #89, execution and containment to #90,
and protected material and custody to #91. Historical benchmarks are unchanged.

## Acceptance observations

The verdict in each row applies separately to its AC and each listed
requirement. All 111 leaf IDs appear once.

| Criterion | Requirements | Verdict | Observation and check |
| --- | --- | --- | --- |
| AC-01 | REQ-01.1, REQ-01.2.1, REQ-01.2.2, REQ-01.2.3, REQ-01.2.4, REQ-01.2.5 | PASSED | The v1 case reopened with its stable ID, family, parents, allocation and track. Unknown fields and versions failed. [cases](../../tests/unit/evaluation/test_cases.py) |
| AC-01 | REQ-01.3.1, REQ-01.3.2, REQ-01.3.3, REQ-01.3.4, REQ-01.4 | PASSED | Independent pins, parser delimiters, ordered questions and context survived. Equal text under two IDs kept separate rights, licenses and permissions. [evidence](../../tests/unit/evaluation/test_evidence.py) |
| AC-01 | REQ-01.8, REQ-02.3 | PASSED | Clearing seven caller lists left the live and reopened records, encodings and independently recomputed digests equal to the original vectors. [cases](../../tests/unit/evaluation/test_cases.py) |
| AC-02 | REQ-02.1, REQ-02.2.1, REQ-02.2.2, REQ-02.2.3, REQ-02.2.4, REQ-02.2.5 | PASSED | The independently constructed key kept three shared facts, distinct promise and arrival roles, and two complete alternatives. [alternatives](../../tests/unit/evaluation/test_alternatives.py) |
| AC-02 | REQ-02.2.6, REQ-02.2.7, REQ-02.2.8, REQ-02.2.9, REQ-02.2.10, REQ-02.2.11, REQ-02.2.12 | PASSED | A reopened key retained cancellation, exclusions, competing estimates, timezone ambiguity, a forbidden assertion, warning severity and the exact rubric. [vocabulary](../../tests/unit/evaluation/test_vocabulary.py) |
| AC-02 | REQ-03.1.1, REQ-03.1.2, REQ-03.1.3, REQ-03.1.4, REQ-03.1.5, REQ-03.1.6 | PASSED | The order number key, typed quantity fields, kilogram pin and closed membership survived. An open unit vocabulary failed under a quantity binding. [vocabulary](../../tests/unit/evaluation/test_vocabulary.py) |
| AC-02 | REQ-03.1.7, REQ-03.1.8, REQ-03.1.9, REQ-03.1.10 | PASSED | Reversing supplier direction and bounds, removing a qualified rule or changing a typed or manual check changed grading identity. [vocabulary](../../tests/unit/evaluation/test_vocabulary.py) |
| AC-02 | REQ-03.1.11, REQ-03.1.12, REQ-03.1.13, REQ-03.1.14 | PASSED | Recovery paths, ordered decision rules, hit policy, semantic endpoints and closure changes affected the key. A mismatched term pin failed. [vocabulary](../../tests/unit/evaluation/test_vocabulary.py) |
| AC-02 | REQ-03.2.1, REQ-03.2.2, REQ-03.2.3, REQ-03.2.4, REQ-03.3 | PASSED | The fixture covered the exact SDK definition union. New local IDs, declaration permutations and nested set reorderings preserved identity. No extraction was involved. [vocabulary](../../tests/unit/evaluation/test_vocabulary.py) |
| AC-02 | REQ-03.4.1, REQ-03.4.2 | PASSED | Only the closed probe vocabulary and existing model bodies describe obligations. No expression runner or case-selected plugin exists. [observables](../../src/domain_kernel/_evaluation/domain/observables.py) |
| AC-03 | REQ-04.1.1, REQ-04.1.2, REQ-04.1.3, REQ-04.1.4, REQ-04.2 | PASSED | Both arms require the same three facts and five probes. Distinct fields and a shared order were checked against swapped dates and a PO 72 join. [alternatives](../../tests/unit/evaluation/test_alternatives.py) |
| AC-03 | REQ-04.3, REQ-04.4, REQ-04.5, REQ-04.6, REQ-04.7 | PASSED | One whole mapping or blind adjudication applies. The hybrid missed both arms. Inverse edges, duplicates and extra emissions kept the common denominator unchanged. [alternatives](../../tests/unit/evaluation/test_alternatives.py) |
| AC-04 | REQ-05.1, REQ-05.2, REQ-05.3, REQ-05.4 | PASSED | One-based labels resolved to exact spans. Independent and conjunctive groups survived. Missing, stale, repeated, wrong-capture and wrong-record references failed. [evidence](../../tests/unit/evaluation/test_evidence.py) |
| AC-05 | REQ-06.1, REQ-06.2.1, REQ-06.2.4, REQ-06.3, REQ-06.4, REQ-06.5 | PASSED | Translation, sibling, distraction and repeat stayed related. All four splits, two tracks and out-of-scope vendor survived. Relabeling, cycles and split conflicts failed. [inventory](../../tests/unit/evaluation/test_inventory.py) |
| AC-05 | REQ-06.2.2, REQ-06.2.3 | PASSED | Dangling parent, case revision, competency question, key revision and substituted input digest each failed independently. [inventory](../../tests/unit/evaluation/test_inventory.py) |
| AC-06 | REQ-07.1.1, REQ-07.1.2, REQ-07.1.3, REQ-07.1.4 | PASSED | Canonical input and private bytes matched separate fixed documents and SHA-256 values. [vectors](../../tests/unit/evaluation/vectors) |
| AC-06 | REQ-07.1.5, REQ-07.1.6 | PASSED | Decision row reversal and composite key order changed identity. Reordering constraints, activity roles, labels and descriptions did not. [vocabulary](../../tests/unit/evaluation/test_vocabulary.py) |
| AC-06 | REQ-07.2.1, REQ-07.2.2, REQ-07.2.3, REQ-07.2.4, REQ-07.2.5 | PASSED | Question order changed the case and input revisions. A rubric change revised the key. Reopening old artifacts and a separate prior result after both changes and an occupied write recovered the original bytes. [inventory](../../tests/unit/evaluation/test_inventory.py) |
| AC-07 | REQ-08.1.1, REQ-08.1.2, REQ-08.1.3, REQ-08.2.1, REQ-08.2.2, REQ-08.2.3, REQ-08.2.4 | PASSED | The complete reader value and bytes held only approved text, question order, context, parser and format. No private marker, path, capture, mapping or grading hash crossed. [cases](../../tests/unit/evaluation/test_cases.py) |
| AC-07 | REQ-08.3, REQ-08.4, REQ-09.2, REQ-09.7 | PASSED | Only execution inputs reached the controlled consumer. Extra answer fields and live objects failed. Host credentials stayed outside all documents. This checks projection only. [cases](../../tests/unit/evaluation/test_cases.py) |
| AC-08 | REQ-07.3, REQ-09.3 | PASSED | Two private keys resolved through different manifests to identical request bytes and digests. Relocation had no effect. Editing allowed context changed the request. [cases](../../tests/unit/evaluation/test_cases.py) |
| AC-09 | REQ-02.4, REQ-02.5, REQ-02.6 | PASSED | The missing-order variant bound with no positive denominator and explicit uncertainty. Missing, abstaining and delivered empty inventories had distinct identities. Missing delivery gave an undefined count, while an empty delivery gave zero. [inventory](../../tests/unit/evaluation/test_inventory.py) |
| AC-09 | REQ-09.1.1, REQ-09.1.2 | PASSED | Malformed versions, duplicate keys and dynamic import fields failed. The benign sentinel stayed unloaded and wrote no file. [cases](../../tests/unit/evaluation/test_cases.py) |
| AC-09 | REQ-09.1.3, REQ-09.4, REQ-09.5 | PASSED | Denied pin or revision in either order gave zero reads and zero simulated dispatches. Two grants produced two reads. Changed bytes failed after an observed read. [evidence](../../tests/unit/evaluation/test_evidence.py) |
| AC-10 | REQ-01.5, REQ-01.6, REQ-01.7.1, REQ-01.7.2, REQ-01.7.3 | PASSED | Manual modeling left evaluation unloaded. Repeated public imports returned identical objects. Installed typing rejected a foreign ID, positional bindings and an executable parser choice. [isolation](../../development/public_api/isolation.py) |
| AC-10 | REQ-01.9, REQ-01.10 | PASSED | Both installed interpreters reopened the fixture without a provider. The core resolution stayed at ten dependencies. An added mandatory package tripped both comparisons. [consumer](../../development/public_api/consumers/evaluation.py) |
| AC-10 | REQ-09.6.1, REQ-09.6.2, REQ-09.6.3 | PASSED | A benign marker was detected in the isolated control and absent from the wheel, public fixtures and CI inputs. Only synthetic case data was added. [package](#package-and-dependency-controls) |

## Package and dependency controls

The implementation and independent archive builds agreed on the wheel
SHA-256 `aea7dc666cf6138008a7214a41084c84de3977f4af6acbc4fc66ee93b641559a`
and source archive SHA-256
`d421a3e89f932fb512d43dd49ec3cc21e4d52fa3b2fc06625c6098e420e31c7b`.
Each installed core profile checked the marker, public identities, cold
imports, primary operations and copied positive and rejected typed calls.
The only added package-root export was `evaluation` (571 to 572). Only
`evaluation.cases` moved from planned to implemented.

With uv 0.13.7, archive the base and candidate separately. Build each
wheel with `uv build --offline --no-sources --wheel`. Compare the five
mandatory `Requires-Dist` entries. For each interpreter create a separate
empty `uv venv --python VERSION ENV` per wheel, install with
`uv pip install --offline --python ENV/bin/python WHEEL` and compare
`uv pip list --python ENV/bin/python --format json`. This independent
resolution uses the same local registry cache for both revisions, separate
from the locked package checks. Both matched all ten dependency names and
versions. In a third disposable archive, `uv add --offline --frozen 'packaging>=25'`
before building added packaging 26.4. The example still ran. Both metadata
and resolved-inventory comparisons correctly failed on both interpreters.

The wheel contained the SDK and its typing marker, with no tests, vectors,
benchmark or local artifacts. A disposable private marker triggered the
scanner on its control file. Scanning every wheel entry, test file, public
consumer and workflow found no occurrence. Inspection confirmed that the
new public data are the synthetic examples above. This control only tests
the supplied marker and inspected changes.

## Reproduction

Use the [contribution environment](../../CONTRIBUTING.md#3-run-the-quality-checks)
and pinned Node, pnpm and uv versions. Set `DK_TEST_POSTGRES_DSN` to a
disposable PostgreSQL instance and `DOMAIN_KERNEL_TOUR_ROBOT_JAR` to the
verified ROBOT 1.9.11 JAR. The integration run used PostgreSQL 18.6 on
a private Unix socket, SQLite and Temurin 25.0.2. The first run failed
two ontology checks because the mise shim could not resolve Java in
the driver's isolated environment. Setting `JAVA_HOME` to the actual
JDK for the test command corrected the launch.

```sh
uv run --locked --no-sync ruff check .
uv run --locked --no-sync ruff format --check .
uv run --locked --no-sync basedpyright
uv run --locked --no-sync pytest -m "not integration"
uv run --locked --no-sync pytest tests/integration/modeling tests/unit/modeling tests/unit/shared/domain tests/unit/shared/test_hashing.py tests/unit/tooling/benchmarks/test_procurement_benchmark.py
uv build --no-sources
for version in 3.13 3.14; do
  uv run --locked --no-sync python -m development.package_checks \
    --python "$version" --wheel dist/*.whl --source dist/*.tar.gz --core-only
done
TURBO_FORCE=true pnpm check:docs
```

Ruff and all BasedPyright diagnostics passed. The fast suite passed 1,200
tests including the API, architecture and procurement controls. The
overlapping modeling and canonical encoding run passed 359 tests. Both
wheel and source profiles passed on both interpreters. All ten documentation
tasks ran uncached and passed, including six browser checks.
