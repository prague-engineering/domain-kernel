---
schema_version: 1
id: dk1-005-sqlite-maintenance-692d2c35
type: verification
created_at: "2026-12-28T17:34:00Z"
producer:
  skill: application-verification
subject:
  work_id: DK1-005
  base_revision: 4c8f5112cdccfe96e25c6956ba5f0b7cd11a699e
  change_reference: "git-tree:692d2c35d7472fa904666dfcee569db44b2e20ae"
  workspace_state: dirty
tags: [sqlite, persistence, compatibility, recovery, independent-acceptance]
references:
  - {kind: issue, ref: "https://github.com/prague-engineering/domain-kernel/issues/78"}
  - {kind: issue, ref: "https://github.com/prague-engineering/domain-kernel/issues/99"}
  - {kind: record, ref: docs/evidence/dk1-004-workspace-ownership.md}
evidence:
  - {kind: contract, ref: docs/architecture/persistence-and-reliability.md}
  - {kind: contract, ref: docs/sqlite-maintenance.md}
  - {kind: test, ref: tests/integration/sdk/test_maintenance.py}
  - {kind: test, ref: tests/unit/sdk/test_maintenance.py}
  - {kind: consumer, ref: development/public_api/consumers/setup.py}
---

# DK1-005 SQLite maintenance verification

The [operator procedure](../sqlite-maintenance.md) keeps the original
workspace selected until the operator verifies a separate copy. For
[#78](https://github.com/prague-engineering/domain-kernel/issues/78), the
tested tree combines [the #161 merge](https://github.com/prague-engineering/domain-kernel/commit/4c8f5112cdccfe96e25c6956ba5f0b7cd11a699e)
with [the maintenance changes](https://github.com/prague-engineering/domain-kernel/commit/36af0bcae4ac26015fc7104b6b3db8dee12a5468).
All 22 implementation files matched the reviewed revision. The tree identifier
above excludes this record. The full-index binary diff against the base,
excluding this record, had SHA-256
`b44fd1ce1f1cd860ffa77c40bc748434e0667e8c06a22381104fcb782c486751`.
The tests used synthetic data and controlled providers.

## What the recovery checks established

| Criterion | Observation |
| --- | --- |
| AC-01 | Capture and restore rejected overlapping stores, replaced parents, aliases, reserved companion paths and destinations inside a sealed backup. That backup remained usable. |
| AC-02 | The snapshot contained a project committed only in the WAL. The reader rejected a different WAL generation and a different final commit even when the frame counts matched. The ordinary reader still refused WAL. The maintenance reader refused a hot rollback journal and accepted a cold one. |
| AC-03 | Separate inspection recomputed logical records, file hashes, publication bytes, pins and deliberate absences. Changed manifests, altered content and conflicting copy policies failed. The receiving policy blocked prohibited reads before staging. |
| AC-04 | Changing the database or a referenced file before imaging or sealing produced zero accepted backups in four trials. All four fresh captures succeeded after exclusion was restored. |
| AC-05 | Separate reader processes verified private stages with matching receipts. Verification rejected swapped destination and backup receipts. Publication and strategy observers recorded zero new entries during verification. |
| AC-06 | Two recoveries preserved all domain identities and publication bytes. Each received a distinct destination identity. A physical layout change preserved the logical comparison. A changed record failed it. |
| AC-07 | The integrated reader reopened the fixed fixture and matched the families below. Unknown generations, mixed declarations and unsupported transitions failed without an upgrade. |
| AC-08 | Interrupted copying, storage exhaustion, permission failure and cancellation left the source and completed backup intact. Before the exclusive move the destination stayed unavailable. After the move or directory sync a new process recognized the committed destination without repeating the move. Contending publishers produced one winner. |
| AC-09 | Two registrations for the same job in separate copies produced independently held histories. One valid decision released only its matching hold. Stale submissions, revocation and lost confirmation were checked across process boundaries. No decision granted execution permission. |
| AC-10 | On Python 3.13 the SQLite, PostgreSQL, data policy, publication and SDK selection passed 594 cases. Five SQLite variants of PostgreSQL checks were inapplicable. All five installed core examples and the four guide blocks ran successfully. |

The [reader](../../src/domain_kernel/maintenance/snapshot_reader.py)
interprets a private image while it owns the SQLite writer lock ranges.
The [inventory](../../src/domain_kernel/maintenance/inventory.py) uses the
existing registered readers. Only a restored installation needs the
[additional history](../../src/domain_kernel/shared/infrastructure/persistence/restoration.py).
It uses the existing guarded transaction. The WS-1 schema stays at
version 16. There is no remote capture, background worker, automatic cutover
or conversion.

The offline [notebook checks](../../tests/integration/tooling/notebook/test_notebook_preview.py)
passed, including a fresh kernel restart without new provider attempts.
The [coverage ledger](../../examples/notebooks/coverage.json) describes the
tour. The [operator procedure](../sqlite-maintenance.md) covers the separate
maintenance journey.

## Compatibility inputs

The producer was built on `def942e850798c9266359a6f4f7721b4636cd1d7`
with the change below. The integrated consumer was built from the tree at the
top of this record. Both wheels identified as `0.1.0a1`. Isolated Python 3.13
processes imported each SDK from its own installed `site-packages` outside
the checkout. The digests identify the actual artifacts.

| Input | SHA-256 |
| --- | --- |
| Earlier producer change | `74eaa2ff4e8579dd95cd42cfc1e597640ebff31fc7538bcff73ec7a01c5035d8` |
| Earlier producer wheel | `1cb2cc4b33aef2a3d9d4f972a2c5860deeeb1df4c81c0c7b99f6b0f35a94dad0` |
| Integrated reader wheel | `e06ff5d6b7dc3d54f5cf189f52db0710c45cf3c45b638298b5f78b5ac7b0935f` |
| Fixed fixture and observation file index | `ed03be7614e6536dbbfbb841cb3630406cd9cf40613b1cc349c1248e93557d30` |

An added folder capture, reference pack and two text retention policies
filled the gaps in an earlier 198-row example. Before capture, a separate
observer recorded the contents of 35 tables with 254 rows, three managed
files and the bytes of three actual wire 2.0 bundles. The two dependency pins
selected a pack and the original published dependency despite the availability
of a newer version. Five source records intentionally lacked local originals.

The observer compared every original row, payload multiplicity and family
version in both destinations. The installed reader reopened each. All 25
ordinary families had nonempty payloads. Each destination also contained a
separate installation record produced by the earlier SDK. All 42 fixture
files matched the retained hashes before and after the read. The integrated
reader also verified two fresh restores from each of the earlier and current
producers. In each pair, the first had one matching reconciliation decision.
The second stayed held. Each of the 96 checks across the two dispatch
boundaries returned the expected eligibility result.

| Version | Persisted families |
| --- | --- |
| 1 | `alignment`, `audit_artifact`, `document`, `evidence`, `excerpt`, `parsed_payload`, `reference_pack`, `source`, `source_manifest`, `source_profile`, `source_revision` |
| 2 | `copy_intent`, `definition`, `extraction_intent`, `extraction_result`, `review_receipt`, `source_ingestion`, `validation_report` |
| 3 | `discovery_run` |
| 4 | `bundle`, `candidate`, `candidate_review`, `decision`, `publication`, `review_case` |
| 1 on restored copies | `restoration` |

Before integration, an independent acceptance run used a writer built from change
`04b8af0f54659bdf0fe76345cbd4b2fa156136a482b70a19c4eb76bdc9f5291f`.
Its wheel had SHA-256
`14b6e9109c68c27ecaf557b6ee8d2bbea6d550fc9c9f849e64921631afd2ece9`.
The reviewer reused the synthetic data builder and derived the expected
inventory separately. Initial verification and retry matched all 26
families, 90 populated field observations and the three publications.
The reader refused eight incompatible inputs. The earlier producer's separate
diagnostic failure remains on record.

The fixed fixtures, independent expectations and build artifacts remain
controlled verification inputs. They contain local file and installation
identities. [#99](https://github.com/prague-engineering/domain-kernel/issues/99)
must repeat qualification against the complete frozen WS-1 inventory with
actual wire 2.0 publications. Test each supported 1.x build when it exists.
The first supported transition requires a fixture from its preceding release.

## Review findings and environment checks

Earlier engineering review and acceptance found defects that required
protecting SQLite companion names, enforcing receiving retention, handling
cold journals and keeping private values out of malformed-input diagnostics.
Further review reproduced three problems in the earlier implementation.
The corrected implementation rejects mismatched WAL pairs and nested
destinations. An independent check over 128 files and three directories
counted one inventory set union in place of 132. This measures construction
count only. After integration an independent engineering reviewer matched
the 22 files. All 89 cases passed, including receiving policy and cold
journal controls.

On the integrated wheel, Python 3.13 and 3.14 recovered the committed value
with active, checkpointed, truncated, reused and multiple-frame WALs.
The source bytes stayed unchanged. Both interpreters rejected mismatched
log and index generations.

The following environment checks apply to the earlier change
`f20ccce80115553f0eba99d76b137ea21406f426d6873d2babde44829a3009b1`.
In a disposable Linux VM the source, backup and recovery used three distinct
filesystems. The independent acceptance run compared a 118-row starting
workspace with a 121-row committed view including WAL. A calibrated observer
detected access to the original before disconnection. With the source
unmounted, verification recovered the committed records and previously
published bytes without source reads. A second unprivileged user could read
the adjacent control and was denied access to both unfinished databases.
The two completed installations remained held. The guest was discarded.
The integrated checks used new processes on the host. They did not repeat
the physical disconnection or the second-user trial.

## Repeat the checks

Use a private canonical temporary directory on a supported local filesystem.
Configure the repository's disposable PostgreSQL backend for the parity checks.
Follow the [operator procedure](../sqlite-maintenance.md) in separate installed
SDK processes. Use the same backup for two fresh destinations and retain its
receipt separately. Compare the original records and stored bundle bytes
before registering work, then reconcile only the first copy and reopen both.

```sh
uv sync --locked --extra ontology --extra inference --extra postgres
uv run --locked --no-sync pytest tests/unit/sdk/test_maintenance.py tests/integration/sdk/test_maintenance.py
uv run --locked --no-sync pytest tests/unit/sdk/public_api tests/unit/shared/infrastructure/test_workspace_format.py
uv run --locked --no-sync pytest tests/integration/sdk/test_sqlite_workspace_safety.py tests/integration/sdk/test_database_compatibility.py tests/integration/shared/infrastructure/test_postgresql.py
```

To verify the installed artifact, build the wheel with
`uv build --offline --no-sources` and install it with the locked dependencies
in a fresh environment outside the checkout. Use isolated Python processes
and confirm the import origin before exercising the recovery procedure.
The Python 3.14 selection ran 100 installed maintenance, SQLite compatibility,
portable bundle, historical bundle and publication checks. It excluded nine
PostgreSQL variants. PostgreSQL parity ran separately on Python 3.13.

The [automated maintenance checks](../../tests/integration/sdk/test_maintenance.py)
cover local SDK behavior. Separate installed builds, the second user and
disconnected filesystems require their own exercises. Managed dispatch
and custom invocation enforcement belong to
[#85](https://github.com/prague-engineering/domain-kernel/issues/85) and
[#87](https://github.com/prague-engineering/domain-kernel/issues/87).

## Compatibility recheck on 29 December 2026

[PR #160](https://github.com/prague-engineering/domain-kernel/pull/160)
changed the [workspace registry](../../src/domain_kernel/shared/infrastructure/persistence/workspace_format.py)
from `discovery_run` v3 to v4. The v3 results above describe the earlier build.
The recheck used [main after #163](https://github.com/prague-engineering/domain-kernel/commit/56d28f62f1995508043411180f7a4ad80b3ac0fb)
and the [rebased candidate](https://github.com/prague-engineering/domain-kernel/commit/7a548e4af017d65d3f41a8574630124744285bff).
The installed wheel had SHA-256
`25e095a803081fb1a500533c9a67d3cd94924d46c5abe6d8f890892869033786`.

Two fresh restores preserved all 25 ordinary families, including a populated
v4 discovery run, 254 rows, three retained files and three wire 2.0 bundles.
Both copies recorded separate restoration histories. Reconciling one left
the other on hold. Inspection of a copied v3 database and restoration from
a copied v3 backup both returned `incompatible`. The inputs stayed unchanged
and no destination appeared. The release transition checks remain with
[#99](https://github.com/prague-engineering/domain-kernel/issues/99).
