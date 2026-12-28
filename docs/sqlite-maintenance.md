# Back up and recover a SQLite workspace

The depot operator wants to upgrade the application while keeping two published
versions, retained documents and an open review. Keep the application pointed
at the original throughout this procedure. Select a verified copy only after
the checks below.

Use an installed SDK with the [local maintenance API](../src/domain_kernel/maintenance/api.py)
and [WS-1 reader](architecture/persistence-and-reliability.md#ws-1-recognition-and-writes).
The code fragments run inside async functions. The host supplies the named
paths, authenticated actor, configuration and work records. The core installation
suffices. No model connection is needed.

## 1. Prepare private storage and stop writers

1. Stop application writers, workers, imports and file transfers. Resolve
   in-flight requests and uncertain deliveries with the external system.
   Keep the exclusion in force through inspection and sealing. An open review
   can remain pending. A sent request can outlive a database transaction.
2. Select local SQLite and named filesystem stores. Choose stable canonical
   paths under operator-controlled parents. Reserve separate, nonexistent
   backup and recovery directories. Avoid aliases, links, network filesystems
   and synchronized folders. Keep room for private SQLite working images,
   the backup, retained files and the recovered workspace. Use an owner-only
   local temporary directory.
3. Use a filesystem with SQLite-compatible POSIX locking, directory locks,
   durable file and directory flushes and exclusive same-filesystem rename.
   The SDK uses Darwin or Linux primitives. Keep the destination parent stable.
   Reject an unprovable mount or source identity and choose a separately
   identifiable location. The host must exclude noncooperating writers and
   changes to mounts and permissions.
4. Protect the backup, staging parent, independent records and temporary
   storage as sensitive data. The host owns encryption at rest, key custody,
   key recovery and access grants. Preserve required keys separately through
   the approved host procedure. Never add keys, environment files, raw model
   journals or credentials to a backup. Existing database records can contain
   retained evidence. Apply the host retention and deletion policy to old
   backups and copies, including those made before a later removal.

## 2. Capture and keep an independent receipt

```python
import domain_kernel as dk
from pydantic import TypeAdapter

maintenance = dk.WorkspaceMaintenance(config=config, actor=actor)
target = maintenance.compatibility()
source = await maintenance.inspect()
window = dk.MaintenanceWindow(actor=actor, inspection=source.token, exclusive=True, quiescent=True)
receipt = await maintenance.backup(
    expected=source, target=target, destination=backup_path, window=window
)
receipt_bytes = TypeAdapter(dk.BackupReceipt).dump_json(receipt)
```

Set each confirmation only when it is true. Compare the returned database
report and the intended reader's target. Keep the exact receipt bytes in
independently protected host storage. A copied manifest cannot authenticate
itself. Losing that receipt requires a fresh capture from a trusted source.

The [reader](../src/domain_kernel/maintenance/snapshot_reader.py) interprets
committed WAL frames on a private pair and creates a rollback-journal image.
Keep the original main file and all sidecars together. Ordinary inspection
continues to refuse live WAL state. Never remove a companion to force a read.

The [inventory](../src/domain_kernel/maintenance/inventory.py) includes the
registered families, record digests, pinned dependencies, wire 2.0 publication
digests, committed originals and exports, their metadata, and known original
absences. Upstream files and unrelated store contents stay outside. An
automatic-copy policy requires missing originals to be resolved. A prohibited
copy policy cannot silently include a previously retained original. Restore
and independent verification apply both the recorded policy and the current
host policy. If either conflicts with the inventory, both operations refuse
without publishing a new workspace. Use the
[retained data procedure](architecture/data-handling.md) first.

Record all effects and allowance use at the origin after capture. They will
be missing from the snapshot. Keep the original available for rollback.

## 3. Stage and verify in different processes

Use a compatible installed build and current host configuration. The original
may be offline. Load the independently held receipt in each process.

```python
receipt = TypeAdapter(dk.BackupReceipt).validate_json(receipt_bytes, strict=True)
pending = await maintenance.restore(
    backup=backup_path,
    receipt=receipt,
    target=maintenance.compatibility(),
    destination=recovery_path,
)
handoff = TypeAdapter(dk.PendingRestore).dump_json(pending)
```

Keep the handoff private and separate from the backup receipt. Pass both to
the verifier through protected host storage. In a **different process** using
the intended SDK installation, run the following.

```python
import domain_kernel as dk
from pydantic import TypeAdapter

verifier = dk.WorkspaceMaintenance(config=verifier_config)
pending = TypeAdapter(dk.PendingRestore).validate_json(handoff, strict=True)
receipt = TypeAdapter(dk.BackupReceipt).validate_json(receipt_bytes, strict=True)
verified = await verifier.verify(restore=pending, receipt=receipt)
host = dk.WorkspaceMaintenance(config=verified.config, actor=actor)
hold = (await host.inspect()).hold
assert hold == verified.hold and not hold.applies
```

Verification reads the records, references, retained files, published bytes
and the additional restoration history. Each destination receives a new ID.
Compare the depot's expected versions, case inventory and published hashes.
Use the exact compatible catalog and family versions. Future, mixed and
unregistered formats require a matching build. There is no automatic conversion.
Repeat the check against the complete frozen WS-1 inventory before v1.0.

## 4. Recover, select or roll back

On `dk.MaintenanceError`, use `code` and `recovery_guidance`. Keep private
paths and receipts out of logs. For a changed source, start again with a fresh
inspection and window. For contention, reestablish exclusion and settle
external activity. For an integrity or storage failure, preserve all copies,
correct storage access or capacity and recover from a fully verified backup.

After a verifier interruption, check whether the final location exists. If
it does, use the same two independent records in a fresh verifier process to
confirm the exact installed result before using it. This readback does not
move it again. A missing, altered or foreign installation gives no usable
result. If the move did not happen, leave the `.dk-pending-*` directory alone
and start a new restore into a fresh location. Never complete a suspect stage
by hand. Do not initialize a stage or open a backup as a live database.

Only the operator can choose to switch the application. Pause writes, compare
what changed at the origin and explicitly select the verified configuration
and named store paths. Restore host-owned integrations and restrictions
separately. Keep the original untouched until rollback is no longer needed.
To roll back, pause both copies and account for intervening writes and effects
before explicitly reselecting the original. Neither choice deletes any data.
Obtain separate disposal consent for each abandoned stage. Confirm its exact
parent and identity before removing only that private tree.

## 5. Reconcile one intended effect

The host independently authenticates the actor, checks the current grant,
registers the exact intent and investigates later and unknown effects. Use
the external ledger and provider deduplication records. A missing local
marker never proves that nothing was sent. For uncertainty use
`later="unresolved"` or `unknown="unresolved"`. Record a consumed allowance
as `later="spent"`. The following example assumes evidence for both outcomes.

```python
assert hold is not None
binding = dk.WorkBinding(
    destination=hold.destination,
    actor=actor,
    intent=exact_intent,
    authority=grant_id,
    revision=grant_revision,
)
await host.set_work_binding(expected=hold, binding=binding)
current = (await host.inspect()).hold
assert current is not None and current.binding == binding
decision = dk.ReconciliationDecision(
    identity=decision_id,
    origin=current.origin,
    snapshot=current.snapshot,
    work=binding,
    later="accounted",
    unknown="deduplicated",
)
result = await host.reconcile(expected=current, decision=decision)
```

Use a fresh process to compare the inspected receipt, decision, resulting
version, reason and applicability. On stale state, inspect both the current
hold and independent host grant again. On lost confirmation, keep execution
held. Read back the exact decision before taking any action. A writer that
stops before commit can leave a cold rollback journal. Maintenance checks
its [journal header](https://www.sqlite.org/fileformat2.html#the_rollback_journal)
and reads a private pair in read-only mode. If recovery may be necessary,
preserve all companions. Do not retry while readback is unavailable.
Only confirmed absence permits another
guarded submission after fresh inspection and authorization. On revocation
call `await host.set_work_binding(expected=current, binding=None)` with a
freshly inspected hold. A replacement registration also invalidates the
earlier resolution. The receipt remains historical evidence.

For every new request, retry or continuation use a fresh inspection and the
current independent grant. `hold.eligible(...)` checks the matching work,
ordinary authorization, original policy and remaining allowance at that
instant. A detached result cannot observe a later revocation. Never reuse
it as authority or restore a spent allowance. Fresh linked work needs its
own authorization. The host owns external deduplication.

The same local check covers managed gateways and custom strategy entry,
including a declared provider-free strategy. This maintenance API only
assesses eligibility. Keep dispatch disabled until enforcement at the actual
invocation sites is qualified under #85, #87 and #99. SDK controls end at
custom strategy entry. They cannot govern its internal transports.
Offline inspection and eligible local readback of committed results remain
available while held.
