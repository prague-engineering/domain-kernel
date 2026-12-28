---
schema_version: 1
id: dk1-003-qualification-2026-12-28
type: verification
created_at: "2026-12-28T13:26:00Z"
producer:
  skill: application-verification
subject:
  work_id: DK1-003
  base_revision: def942e850798c9266359a6f4f7721b4636cd1d7
  workspace_state: clean
  change_reference: "git-tree:b6c0a198ba02d1a18efe3a23e9d69b9cc1983d06"
tags: [discovery, storage, authorization, replay, installation]
references:
  - {kind: issue, ref: "https://github.com/prague-engineering/domain-kernel/issues/76"}
  - {kind: implementation, ref: "https://github.com/prague-engineering/domain-kernel/pull/156"}
  - {kind: correction, ref: "https://github.com/prague-engineering/domain-kernel/pull/161"}
evidence:
  - {kind: contract, ref: docs/architecture/data-handling.md}
  - {kind: test, ref: tests/unit/sdk/test_data_policy.py}
  - {kind: test, ref: tests/unit/discovery/infrastructure/test_litellm_gateway.py}
  - {kind: test, ref: tests/integration/discovery/test_managed_delivery.py}
  - {kind: test, ref: tests/unit/tooling/test_pillow_exception.py}
---

# DK1-003 qualification after PR #156

**Partial as of 28 December 2026.** AC-01 through AC-09 passed for the
implemented scope of [#76](https://github.com/prague-engineering/domain-kernel/issues/76).
AC-10 requires the hosted installation and security results for the current
revision. The independent acceptance decision remains open. This record
supplements the [original verification](dk1-003-data-handling.md).

## Which revision was tested

The issue body at 2026-12-26T15:06:22Z had SHA-256
`a09835c1f30d45149ec408330349acb7ec4afdc3bb970e5044112e35bcba0302`.
The final [#156](https://github.com/prague-engineering/domain-kernel/pull/156)
head `d092dfc293c6a206683706f3f41213b4bca871e5` and squash
`b8ef59d04531cc7bcc514870edd04b92593b030d` have identical Git trees.
The [PR](https://github.com/prague-engineering/domain-kernel/actions/runs/52126422874),
[merge](https://github.com/prague-engineering/domain-kernel/actions/runs/52134773455)
and [subsequent #159 merge](https://github.com/prague-engineering/domain-kernel/actions/runs/52274649063)
each recorded 34 installation reports. In each set, 12 reports depended on
that run's Pillow exception. Those reports apply only to their own revisions.

The new checks used the #159 merge plus the twelve files in
[the SDK correction](https://github.com/prague-engineering/domain-kernel/commit/d6e735317602b901a8b077e356dab943c6da91fb).
All twelve file hashes matched the independently reviewed patch at commit
time. The later CI change has separate scope and tests below.

| Local artifact | SHA-256 |
| --- | --- |
| Reviewed patch | `d51eda8361bcb9dfb1e867d1efb1e5c81d8acc53f53f63ad0dcc415cc5147981` |
| Wheel | `2e3dbba661ae3493c7b9655c77170cc6d9c828dc651be23d166ddb1694ad5471` |
| Source distribution | `3007ca4770490cf848dfaeb4b95933c4118eafa711c522d22e755ce7afc6eaff` |

## Findings and checks

Two regressions were reproducible on the merged base. First,
[inspection](../../tests/unit/sdk/test_data_policy.py) attributed an omitted
gateway limit to the caller. The binding now preserves supplied keyword
names across nested gateways, including an explicit default or `None`.
Second, a synthetic provider could put free text in a finish reason.
[Usage logging](../../tests/unit/discovery/infrastructure/test_litellm_gateway.py)
now omits that field. The [managed handoff](../../tests/integration/discovery/test_managed_delivery.py)
validates one choice before LiteLLM logs or normalizes it. An unsupported
reply after dispatch stays unresolved. Reopening does not repeat the send.

Of 147 binding requirements, 133 passed and 14 depend on future worker or
exchange support in #120 and #123. The tests used synthetic data, local
receivers and preinstalled assets. No live inference service participated.

| Criteria | Observations on the corrected SDK |
| --- | --- |
| AC-01 and AC-02 | Inspection preserved origins and tied limits. File, database and log checks distinguished private originals, requests and replies from permitted quotations and attribution. |
| AC-03 | Capture and historical reads varied body permissions independently. Two existing nonprivileged users tested the same journal in a searchable directory. The reader could read a neighboring control but could only read the journal when its mode changed from 0600 to 0644. The SDK refused capture in that state without changing the bytes or sending a request. Restoring private access allowed one send and offline replay. A second observer repeated the access check independently. |
| AC-04 | Interruptions before and after the removal commit and a separate reader after restart confirmed one attributable outcome. Permitted quotations and published bytes survived. This checks logical removal only. |
| AC-05 through AC-08 | Controlled receivers saw permitted calls and no unauthorized send after destination or permission changes. Missing assets and unavailable listeners caused no silent fallback. Cancellation, damaged replay bodies and uncertain delivery did not trigger a repeat. |
| AC-09 | The [guide](../architecture/data-handling.md) and consumer checks distinguish SDK enforcement from host storage, backups and external retention. |
| AC-10 | The local regression and installation checks below passed within their stated scope. The strict audit reported the finding below. Use the current [PR checks](https://github.com/prague-engineering/domain-kernel/pull/161/checks) for hosted results. |

On macOS, the initial Python 3.13 SDK run passed 2,397 cases with 11 skips.
Five more passed with the required OCR and ontology assets. Five SQLite
variants were inapplicable and the journey requiring two publisher PDFs
was outside the synthetic input scope. Six notebook tests passed separately.
The 3.14 selection passed 1,267. Both interpreters produced all 168 required
controls. All 34 local installed profiles passed the selected functional
checks. The Linux jobs separately check dependency resolution, age and
advisory records.

Independent engineering review passed on the SDK correction with 167 cases.
The independent acceptance exercise passed 196 selected cases and the
separate journal access check. The original AC-10 blocker remains recorded.
Verify the final hosted reports and integrated revision before closing #76.
The #84 receipt checks depend on attributable outcomes without implicit
body retention. The #95 checks depend on offline asset refusal and recovery.

## Temporary Pillow disposition for PR #161

The [initial PR audit](https://github.com/prague-engineering/domain-kernel/actions/runs/52304195605/job/161758298988)
and strict local audit reported [GHSA-rr9w-vmjp-9cg9](https://github.com/advisories/GHSA-rr9w-vmjp-9cg9)
for Pillow 13.0.0. On 28 December 2026 the [OSV record](https://osv.dev/vulnerability/GHSA-rr9w-vmjp-9cg9)
listed no fix and [PyPI](https://pypi.org/project/pillow/) still listed
13.0.0 as the latest release. The maintainer authorized a new exception for
controlled CI inputs under the limits used for [#159](dk1-017-scoring.md#temporary-pillow-disposition-for-pr-159).
The ImageMath process crash risk remains.

The [locked audit](../../development/audit_locked.sh) covers only SDK
0.1.0a1 on the same-repository branch `fix/76-data-handling-qualification`
in [#161](https://github.com/prague-engineering/domain-kernel/pull/161) against
`main` at `def942e850798c9266359a6f4f7721b4636cd1d7` and the
first CI attempt on its confirmed merge from that base. Local audits,
other PRs, unrelated pushes, tags, schedules and manual runs stay strict.

The [installation check](../../development/consumer_install/pillow.py)
requires the audit output on the same revision. Only transitive Pillow
13.0.0 in `documents`, `documents-specialty`, `documents+documents-specialty`,
`documents+documents-media`, `documents+inference` and `combined` qualifies.
Reports retain the finding. Other findings still block. The seven-day
cooldown and dependency pins are unchanged.

The exception ends at 00:00 UTC on 7 January 2027 or earlier on a newer
release, changed advisory or missing evidence. Remove the exception and
repeat both audits when ordinary enforcement resumes.

## Focused reproduction

With the locked development and inference dependencies, use Bash and jq
for the [scope tests](../../tests/unit/tooling/test_pillow_exception.py).
Five tests failed against the previous rules. All 29 passed after binding
the PR and rejecting the earlier approval variables. Both Python versions
again passed the 168 registered controls with the new tooling.

```sh
bash -n development/audit_locked.sh
uv run --locked pytest -q tests/unit/tooling/test_pillow_exception.py
uv run --locked --extra inference --extra discovery-workflow pytest -q \
  tests/unit/sdk/test_data_policy.py \
  tests/unit/discovery/infrastructure/test_litellm_gateway.py \
  tests/integration/discovery/test_managed_delivery.py
```

For the full installed matrix and both control exports, follow the
[CI workflow](../../.github/workflows/ci.yml) and the
[installation scenarios](../../development/consumer_install/scenarios.toml).
