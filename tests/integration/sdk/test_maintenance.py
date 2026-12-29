"""Exercise private maintenance against actual SQLite files."""

from __future__ import annotations

import asyncio
import errno
import sqlite3
import sys
from contextlib import closing
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from threading import Event
from typing import TYPE_CHECKING

import pytest
from pydantic import TypeAdapter

import domain_kernel as dk
from domain_kernel._database import SQLiteSettings, SQLiteUnitOfWorkFactory
from domain_kernel.discovery.infrastructure.workspace_inference_access import (
    WorkspaceInferenceAccess,
)
from domain_kernel.maintenance import archive, operations, storage

if TYPE_CHECKING:
    from domain_kernel.maintenance.inventory import Manifest
from tests.support.discovery.create_discovery_workspace import create_discovery_workspace
from tests.support.discovery.make_request import make_request
from tests.support.discovery.v23_gateway import V23Gateway
from tests.support.modeling.attribution import AUTHOR

pytestmark = [pytest.mark.integration, pytest.mark.asyncio]


async def test_wal_capture_preserves_all_original_bytes(tmp_path: Path) -> None:
    config = dk.ClientConfiguration(base_dir=tmp_path)
    client = dk.Client(config=config)
    _ = await client.create_project(name="depot")
    db = tmp_path / ".domain-kernel/state.sqlite3"
    maintenance = dk.WorkspaceMaintenance(config=config, actor="operator")
    with closing(sqlite3.connect(database=db)) as writer:
        _ = writer.execute("PRAGMA journal_mode=WAL")
        _ = writer.execute("PRAGMA wal_autocheckpoint=0")
        _ = writer.execute("UPDATE dk_project SET display_name='WAL approval'")
        writer.commit()
        before = {p: p.read_bytes() for p in db.parent.iterdir()}
        assert (await client.inspect_database()).code == "database_snapshot_required"
        selected = await maintenance.inspect()
        assert selected.database.status == "ready"
        backup = tmp_path / "backup"
        receipt = await maintenance.backup(
            expected=selected,
            target=maintenance.compatibility(),
            destination=backup,
            window=dk.MaintenanceWindow(
                actor="operator", inspection=selected.token, exclusive=True, quiescent=True
            ),
        )
        assert receipt.origin == selected.origin
        with closing(
            sqlite3.connect(database=(backup / "state.sqlite3").as_uri() + "?mode=ro", uri=True)
        ) as image:
            assert image.execute("SELECT display_name FROM dk_project").fetchone() == (
                "WAL approval",
            )
            assert image.execute("PRAGMA journal_mode").fetchone() == ("delete",)
        assert before == {p: p.read_bytes() for p in db.parent.iterdir()}


def _wal_branch(*, path: Path, image: bytes, log: bytes, label: str) -> tuple[bytes, bytes]:
    """Make a second genuine commit, optionally starting a fresh WAL generation."""
    _ = path.write_bytes(image)
    wal = path.with_name(path.name + "-wal")
    if log:
        _ = wal.write_bytes(log)
    with closing(sqlite3.connect(database=path)) as writer:
        if not log:
            _ = writer.execute("UPDATE dk_project SET display_name='seed'")
            writer.commit()
        _ = writer.execute("UPDATE dk_project SET display_name=?", (label,))
        writer.commit()
        return wal.read_bytes(), path.with_name(path.name + "-shm").read_bytes()


@pytest.mark.parametrize("mismatch", ["generation", "commit"])
async def test_wal_rejects_different_commits_at_the_same_frame(
    tmp_path: Path, mismatch: str
) -> None:
    config = dk.ClientConfiguration(base_dir=tmp_path / "source")
    _ = await dk.Client(config=config).create_project(name="depot")
    db = Path(config.base_dir) / ".domain-kernel/state.sqlite3"
    wal = db.with_name("state.sqlite3-wal")
    shm = db.with_name("state.sqlite3-shm")
    with closing(sqlite3.connect(database=db)) as writer:
        assert writer.execute("PRAGMA journal_mode=WAL").fetchone() == ("wal",)
        _ = writer.execute("UPDATE dk_project SET display_name='seed'")
        writer.commit()
        image, seed = db.read_bytes(), wal.read_bytes()

    log, index = _wal_branch(path=tmp_path / "first", image=image, log=seed, label="first")
    other, foreign = _wal_branch(
        path=tmp_path / "other",
        image=image,
        log=seed if mismatch == "commit" else b"",
        label="other",
    )
    assert index[16:20] == foreign[16:20] != bytes(4)
    assert (index[32:40] == foreign[32:40]) == (mismatch == "commit")
    assert index[24:32] != foreign[24:32]
    _ = db.write_bytes(image)
    _ = wal.write_bytes(other)
    _ = shm.write_bytes(index)
    before = _tree(db.parent)
    destination = tmp_path / "backup"
    with pytest.raises(dk.MaintenanceError) as refused:
        _ = await _backup(config=config, path=destination)
    assert refused.value.code == "integrity"
    assert not destination.exists()
    assert _tree(db.parent) == before

    _ = wal.write_bytes(log)
    _ = await _backup(config=config, path=destination)
    with closing(sqlite3.connect(database=destination / "state.sqlite3")) as restored:
        assert restored.execute("SELECT display_name FROM dk_project").fetchall() == [("first",)]


async def _backup(*, config: dk.ClientConfiguration, path: Path) -> dk.BackupReceipt:
    maintenance = dk.WorkspaceMaintenance(config=config, actor="operator")
    check = await maintenance.inspect()
    return await maintenance.backup(
        expected=check,
        target=maintenance.compatibility(),
        destination=path,
        window=dk.MaintenanceWindow(
            actor="operator", inspection=check.token, exclusive=True, quiescent=True
        ),
    )


async def _verify(
    *,
    pending: dk.PendingRestore,
    receipt: dk.BackupReceipt,
    refusal: str | None = None,
    policy: dk.DocumentCopyPolicy = dk.DocumentCopyPolicy.ON_REQUEST,
) -> None:

    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-I",
        "-c",
        """
import asyncio,sys
import domain_kernel as dk
from pydantic import TypeAdapter
async def inspect():
    adapter=TypeAdapter(tuple[dk.PendingRestore,dk.BackupReceipt,str|None,str])
    pending,receipt,refusal,policy=adapter.validate_json(sys.stdin.buffer.read(),strict=True)
    try:
        restrictions=dk.DataRetentionPolicy(document_copies=dk.DocumentCopyPolicy(policy))
        verifier=dk.WorkspaceMaintenance(config=dk.ClientConfiguration(retention=restrictions))
        result=await verifier.verify(restore=pending,receipt=receipt)
    except dk.MaintenanceError as exc:
        if exc.code!=refusal:
            raise
        return
    assert refusal is None
    operator=dk.WorkspaceMaintenance(config=result.config)
    current=await operator.inspect()
    assert current.hold==result.hold and not result.hold.applies
    assert result.hold.destination==pending.instance
    assert (await dk.Client(config=result.config).inspect_database()).status=="ready"
asyncio.run(inspect())
""",
        stdin=asyncio.subprocess.PIPE,
    )
    _ = await process.communicate(
        TypeAdapter(tuple[dk.PendingRestore, dk.BackupReceipt, str | None, str]).dump_json(
            (pending, receipt, refusal, policy.value)
        )
    )
    assert process.returncode == 0


async def test_offline_restoration_and_registration(tmp_path: Path) -> None:
    source = tmp_path / "original"
    config = dk.ClientConfiguration(base_dir=source)
    client = dk.Client(config=config)
    _ = await client.create_project(name="depot")
    backup = tmp_path / "backup"
    receipt = await _backup(config=config, path=backup)
    _ = source.rename(tmp_path / "offline")
    maintenance = dk.WorkspaceMaintenance(config=config)
    destination = tmp_path / "recovered"
    pending = await maintenance.restore(
        backup=backup, receipt=receipt, target=maintenance.compatibility(), destination=destination
    )
    assert not destination.exists()
    with pytest.raises(dk.MaintenanceError, match="separate SDK process"):
        _ = await maintenance.verify(restore=pending, receipt=receipt)
    await _verify(pending=pending, receipt=receipt)
    await _verify(pending=pending, receipt=receipt)
    assert not source.exists()
    restored = dk.WorkspaceMaintenance(
        config=dk.ClientConfiguration.model_validate(
            {
                "base_dir": destination,
                "database": {"type": "sqlite", "path": "state.sqlite3"},
                "storage": {
                    "artifact_store": {
                        "name": "artifacts",
                        "root": "stores/0",
                        "type": "filesystem",
                    }
                },
            }
        ),
        actor="operator",
    )
    hold = (await restored.inspect()).hold
    assert hold is not None
    assert not hold.applies
    work = dk.WorkBinding(
        actor="operator", destination=hold.destination, intent="job", authority="host-a", revision=1
    )
    registered = await restored.set_work_binding(expected=hold, binding=work)
    assert registered == (await restored.inspect()).hold
    decision = dk.ReconciliationDecision(
        identity="resolution",
        origin=hold.origin,
        snapshot=hold.snapshot,
        work=work,
        later="accounted",
        unknown="excluded",
    )
    result = await restored.reconcile(expected=registered, decision=decision)
    now = (await restored.inspect()).hold
    assert now is not None
    assert now.receipt == result
    assert now.applies
    assert now.version == registered.version + 1
    with pytest.raises(dk.MaintenanceError, match="current hold"):
        _ = await restored.reconcile(expected=registered, decision=decision)
    expired = await restored.set_work_binding(expected=now, binding=None)
    assert expired.receipt == result
    assert not expired.applies
    assert expired.version == now.version + 1
    assert (await restored.inspect()).hold == expired


async def _depot(root: Path, /) -> bytes:

    model, revision = await create_discovery_workspace(path=root, gateway=V23Gateway())
    run = await model.discover(sources=(revision,))
    assert (await model.list_review_cases(run_id=run.id)).items
    project = await dk.Client(
        config=dk.ClientConfiguration(base_dir=root), actor="editor"
    ).create_project(name="depot")
    input_file = root / "terms.pdf"
    _ = input_file.write_bytes(b"%PDF-1.7\n%retained\n%%EOF")
    captured = await project.ingest_source(
        source=dk.PDF(path="terms.pdf"),
        name="terms",
        retain_original=dk.CopyTo(store="artifacts"),
        idempotency_key="terms",
    )
    _ = input_file.write_bytes(b"%PDF-1.7\n%excluded\n%%EOF")
    _ = await project.ingest_source_revision(
        source_id=captured.source_id, source=dk.PDF(path="terms.pdf")
    )
    shared = await project.create_model(
        kind=dk.ModelKind.OBSERVED, name="shared", description="Inventory."
    )
    case = await shared.propose_definition(
        name="part",
        meaning="Stock item.",
        support=dk.ProposedSupport(origin=AUTHOR),
        body=dk.ConceptDefinition(),
        reason="Name the item.",
    )
    _ = await shared.record_decision(
        case=case, decision=dk.AcceptChanges(reason="Verified."), idempotency_key="part"
    )
    first = await shared.publish(
        publication=await shared.prepare_publication(), version="1.0.0", reason="First release."
    )
    part = first.get_concept(name="part")
    local = await project.create_model(
        kind=dk.ModelKind.PROPOSED,
        name="stock",
        description="Available parts.",
        dependencies=[first.model_version],
    )
    builder = dk.DomainModelBuilder(authorship=AUTHOR, model_info=local.info)
    reference = dk.PinnedDefinitionReference(
        model=first.model_version, definition_id=part.id, definition_revision=part.revision
    )
    _ = builder.add_concept(
        name="allocation",
        meaning="An allocated part.",
        attributes=[dk.AttributeDefinition.reference(name="part", required=True, target=reference)],
    )
    proposal = await local.propose_change_plan(
        plan=builder.build_change_plan(reason="Reserve a part.")
    )
    _ = await local.record_decision(case=proposal, decision=dk.AcceptChanges(reason="Correct."))
    released = await local.publish(
        publication=await local.prepare_publication(), version="1.0.0", reason="First allocation."
    )
    _ = await local.export(
        bundle=released, store="artifacts", path="depot.json", idempotency_key="export"
    )
    edit = await shared.propose_definition(
        name="bin",
        meaning="Provisional.",
        support=dk.ProposedSupport(origin=AUTHOR),
        body=dk.ConceptDefinition(),
        reason="Locate parts.",
    )
    _ = await shared.record_decision(
        case=edit,
        decision=dk.EditDefinition(
            target=edit.definitions[0],
            meaning="One shelf location.",
            support=dk.ProposedSupport(origin=replace(AUTHOR, reason="Shelf verified.")),
            reason="Limit scope.",
        ),
        idempotency_key="edit",
    )
    other = await shared.propose_definition(
        name="discard", meaning="Discard a part.", body=dk.ConceptDefinition(), reason="Incorrect."
    )
    _ = await shared.record_decision(case=other, decision=dk.RejectChanges(reason="Unsupported."))
    _ = await shared.publish(
        publication=await shared.prepare_publication(), version="1.1.0", reason="Updated."
    )
    return released.serialize()


async def test_two_private_copies(tmp_path: Path) -> None:
    source = tmp_path / "source"
    source.mkdir()
    publication = await _depot(source)
    config = dk.ClientConfiguration(base_dir=source)
    maintenance = dk.WorkspaceMaintenance(config=config)
    db = source / ".domain-kernel/state.sqlite3"
    backup = tmp_path / "snapshot"
    files = _tree(db.parent / "artifacts")
    _ = (source / "host.env").write_bytes(b"fixture-credential")
    _ = (db.parent / "artifacts" / "host.key").write_bytes(b"fixture-host-key")
    with closing(sqlite3.connect(database=db)) as writer:
        assert writer.execute("PRAGMA journal_mode=WAL").fetchone() == ("wal",)
        _ = writer.execute("PRAGMA wal_autocheckpoint=0")
        _ = writer.execute("UPDATE dk_project SET display_name='WAL approval' WHERE name='depot'")
        writer.commit()
        expected = _records(db)
        receipt = await _backup(config=config, path=backup)
    assert _records(backup / "state.sqlite3") == expected
    assert _tree(backup / "stores/0") == files
    _no_host_material(backup)
    destinations: set[str] = set()
    for name in ("first", "second"):
        destination = tmp_path / name
        pending = await maintenance.restore(
            backup=backup,
            receipt=receipt,
            target=maintenance.compatibility(),
            destination=destination,
        )
        assert pending.instance not in destinations
        destinations.add(pending.instance)
        await _verify(pending=pending, receipt=receipt)
        assert _records(destination / "state.sqlite3") == expected
        assert _tree(destination / "stores/0") == files
        _no_host_material(destination)
        assert (
            next((destination / "stores/0/projects").glob("*/depot.json")).read_bytes()
            == publication
        )


def _installed(root: Path, /) -> dk.ClientConfiguration:
    return dk.ClientConfiguration.model_validate(
        {
            "base_dir": root,
            "database": {"type": "sqlite", "path": "state.sqlite3"},
            "storage": {
                "artifact_store": {"type": "filesystem", "name": "artifacts", "root": "stores/0"}
            },
        }
    )


def _tree(folder: Path, /) -> dict[str, bytes]:
    return {str(p.relative_to(folder)): p.read_bytes() for p in folder.rglob("*") if p.is_file()}


def _window(check: dk.WorkspaceInspection, /) -> dk.MaintenanceWindow:
    return dk.MaintenanceWindow(
        actor="operator", inspection=check.token, exclusive=True, quiescent=True
    )


async def _fixture(root: Path, /) -> dk.ClientConfiguration:
    source = root / "original"
    config = dk.ClientConfiguration(base_dir=source)
    project = await dk.Client(config=config, actor="editor").create_project(name="depot")
    _ = (source / "terms.pdf").write_bytes(b"%PDF-1.7\n%retained\n%%EOF")
    _ = await project.ingest_source(
        name="terms", source=dk.PDF(path="terms.pdf"), retain_original=dk.CopyTo(store="artifacts")
    )
    return config


async def test_window_source_and_target_are_independent(tmp_path: Path) -> None:
    config = await _fixture(tmp_path)
    maintenance = dk.WorkspaceMaintenance(config=config, actor="operator")
    check = await maintenance.inspect()
    target = maintenance.compatibility()
    final = tmp_path / "backup"
    window = _window(check)
    for invalid in (
        replace(window, actor="other"),
        replace(window, exclusive=False),
        replace(window, quiescent=False),
        replace(window, inspection="old"),
    ):
        with pytest.raises(dk.MaintenanceError, match="exclusion"):
            _ = await maintenance.backup(
                expected=check, target=target, window=invalid, destination=final
            )
    for changed in (
        replace(target, generation="WS-2"),
        replace(target, wire="3.0"),
        replace(target, families=target.families[:-1]),
        replace(target, schema_version="17"),
    ):
        with pytest.raises(dk.MaintenanceError, match="compatible"):
            _ = await maintenance.backup(
                expected=check, target=changed, window=window, destination=final
            )
    db = Path(check.origin.database.path)
    retained = next((db.parent / "artifacts/sources").glob("*/*"))
    previous = retained.read_bytes()
    _ = retained.write_bytes(b"unsupported")
    with pytest.raises(dk.MaintenanceError, match="complete verified"):
        _ = await maintenance.backup(
            expected=check, target=target, window=window, destination=final
        )
    retained.unlink()
    with pytest.raises(dk.MaintenanceError):
        _ = await maintenance.inspect()
    _ = retained.write_bytes(previous)
    previous_db = await asyncio.to_thread(db.rename, db.with_suffix(".before"))
    _ = await asyncio.to_thread(db.write_bytes, await asyncio.to_thread(previous_db.read_bytes))
    with pytest.raises(dk.MaintenanceError, match="Reinspect"):
        _ = await maintenance.backup(
            expected=check, target=target, window=window, destination=final
        )
    assert not final.exists()
    with closing(sqlite3.connect(database=db)) as writer:
        _ = writer.execute("BEGIN IMMEDIATE")
        with pytest.raises(dk.MaintenanceError, match="Stop other writers"):
            _ = await maintenance.inspect()
        writer.rollback()
    fresh = await maintenance.inspect()
    final.mkdir()
    _ = (final / "private").write_bytes(b"unrelated")
    for occupied in (
        final,
        db,
        db.parent / "artifacts/new",
        db.parent,
        *(Path(str(db) + suffix) for suffix in ("-wal", "-shm", "-journal")),
        db.parent / ".dk-backup",
        db.parent / ".dk-install",
    ):
        with pytest.raises(dk.MaintenanceError, match="separate unused"):
            _ = await maintenance.backup(
                expected=fresh, target=target, window=_window(fresh), destination=occupied
            )
    assert _tree(final) == {"private": b"unrelated"}
    assert (await dk.Client(config=config).inspect_database()).status == "ready"
    _ = await _backup(config=config, path=tmp_path / "valid")


async def test_existing_backup_cannot_contain_a_new_capture_or_restore(tmp_path: Path) -> None:
    config = await _fixture(tmp_path)
    maintenance = dk.WorkspaceMaintenance(config=config)
    target = maintenance.compatibility()
    first, other = tmp_path / "first", tmp_path / "other"
    receipt = await _backup(config=config, path=first)
    second = await _backup(config=config, path=other)
    sealed = _tree(first)
    inspection = await maintenance.inspect()
    for parent in (first, first / "stores/0"):
        with pytest.raises(dk.MaintenanceError, match="separate unused"):
            _ = await maintenance.backup(
                expected=inspection,
                target=target,
                window=_window(inspection),
                destination=parent / "nested",
            )
        with pytest.raises(dk.MaintenanceError, match="separate unused"):
            _ = await maintenance.restore(
                backup=other, receipt=second, target=target, destination=parent / "restored"
            )
        assert not list(parent.glob(".dk-pending-*"))
    assert _tree(first) == sealed
    pending = await maintenance.restore(
        backup=first, receipt=receipt, target=target, destination=tmp_path / "recovered"
    )
    await _verify(pending=pending, receipt=receipt)
    assert _tree(first) == sealed


async def test_sealed_backup_and_separation(tmp_path: Path) -> None:
    config = await _fixture(tmp_path)
    maintenance = dk.WorkspaceMaintenance(config=config)
    target = maintenance.compatibility()
    backup = tmp_path / "backup"
    receipt = await _backup(config=config, path=backup)
    original = _tree(backup)
    other = await _backup(config=config, path=tmp_path / "other")
    final = tmp_path / "destination"
    assert receipt.snapshot != other.snapshot
    alias = tmp_path / "alias"
    alias.symlink_to(tmp_path, target_is_directory=True)
    for blocked in (
        alias / "child",
        backup / "child",
        tmp_path / "original/.domain-kernel/artifacts/child",
        tmp_path / "original/.domain-kernel/state.sqlite3",
    ):
        with pytest.raises(dk.MaintenanceError):
            _ = await maintenance.restore(
                backup=backup, receipt=receipt, target=target, destination=blocked
            )
    bad = replace(
        receipt, origin=replace(receipt.origin, database=replace(receipt.origin.database, device=0))
    )
    for invalid in (other, bad, replace(receipt, manifest="missing")):
        with pytest.raises(dk.MaintenanceError):
            _ = await maintenance.restore(
                backup=backup, receipt=invalid, target=target, destination=final
            )
    assert not await asyncio.to_thread(lambda: list(tmp_path.glob(".dk-pending-*")))
    assert not final.exists()
    for path, content in original.items():
        file = backup / path
        _ = file.write_bytes(content + b"x")
        with pytest.raises(dk.MaintenanceError):
            _ = await maintenance.restore(
                backup=backup, receipt=receipt, target=target, destination=final
            )
        _ = file.write_bytes(content)
    pending = await maintenance.restore(
        backup=backup, receipt=receipt, target=target, destination=final
    )
    stage = Path(pending.stage.path)
    before = _tree(stage)
    incomplete = dk.Client(config=_installed(stage))
    assert (await incomplete.inspect_database()).status != "ready"
    with pytest.raises(dk.DatabaseCompatibilityError):
        await incomplete.initialize_database()
    with pytest.raises(dk.DatabaseCompatibilityError):
        _ = await incomplete.list_projects()
    assert _tree(stage) == before
    await _verify(pending=pending, receipt=other, refusal="verification")
    await _verify(
        pending=replace(pending, instance="different"), receipt=receipt, refusal="verification"
    )
    assert not final.exists()
    with closing(sqlite3.connect(database=stage / "state.sqlite3")) as writer:
        _ = writer.execute("VACUUM")
    await _verify(pending=pending, receipt=receipt)
    assert _tree(backup) == original
    assert (await maintenance.inspect()).origin == receipt.origin


async def test_copy_policy_and_removal(tmp_path: Path) -> None:
    config = dk.ClientConfiguration(base_dir=tmp_path / "original")
    project = await dk.Client(config=config, actor="editor").create_project(name="depot")
    input_file = tmp_path / "original/terms.pdf"
    _ = input_file.write_bytes(b"%PDF-1.7\n%retained\n%%EOF")
    capture = await project.ingest_source(
        name="other", source=dk.PDF(path="terms.pdf"), retain_original=dk.CopyTo(store="artifacts")
    )
    inventory = await project.inspect_retained_data(source_revision=capture.revision)
    copies = tuple(
        item.reference
        for item in inventory.items
        if item.reference.category is dk.DataCategory.ORIGINAL
    )
    assert copies
    plan = await project.plan_data_removal(targets=copies)
    assert (await project.remove_data(plan=plan, idempotency_key="remove")).verified
    input_file.unlink()
    strict = config.model_copy(update={"retention": dk.DataRetentionPolicy.archive()})
    with pytest.raises(dk.MaintenanceError):
        _ = await dk.WorkspaceMaintenance(config=strict).inspect()
    backup = tmp_path / "sealed"
    receipt = await _backup(config=config, path=backup)
    assert not _tree(backup / "stores")
    recovery = dk.WorkspaceMaintenance(config=config)
    pending = await recovery.restore(
        backup=backup,
        receipt=receipt,
        target=recovery.compatibility(),
        destination=tmp_path / "copy",
    )
    await _verify(pending=pending, receipt=receipt)
    _ = await _backup(config=_installed(tmp_path / "copy"), path=tmp_path / "again")


async def test_guarded_submission_and_registration_race(tmp_path: Path) -> None:
    config = await _fixture(tmp_path)
    backup = tmp_path / "sealed"
    receipt = await _backup(config=config, path=backup)
    maintenance = dk.WorkspaceMaintenance(config=config)
    final = tmp_path / "verified"
    pending = await maintenance.restore(
        backup=backup, receipt=receipt, target=maintenance.compatibility(), destination=final
    )
    await _verify(pending=pending, receipt=receipt)
    host = dk.WorkspaceMaintenance(config=_installed(final), actor="operator")
    hold = (await host.inspect()).hold
    assert hold is not None
    work = dk.WorkBinding(
        actor="operator",
        destination=hold.destination,
        intent="job",
        authority="account",
        revision=1,
    )
    decision = dk.ReconciliationDecision(
        identity="resolution",
        origin=hold.origin,
        snapshot=hold.snapshot,
        work=work,
        later="accounted",
        unknown="deduplicated",
    )
    with pytest.raises(dk.MaintenanceError):
        _ = await host.reconcile(expected=hold, decision=decision)
    current = await host.set_work_binding(expected=hold, binding=work)
    attempts = (
        replace(work, actor="other"),
        replace(work, authority="other"),
        replace(work, revision=2),
        replace(work, intent="other"),
        replace(work, destination="other"),
    )
    for other in (
        replace(decision, origin="other"),
        replace(decision, snapshot="other"),
        replace(decision, identity=""),
        *(replace(decision, work=item) for item in attempts),
    ):
        with pytest.raises(dk.MaintenanceError):
            _ = await host.reconcile(expected=current, decision=other)
    assert (await host.inspect()).hold == current
    outcome = await asyncio.gather(
        host.reconcile(expected=current, decision=decision),
        host.reconcile(expected=current, decision=replace(decision, identity="other")),
        return_exceptions=True,
    )
    assert sum(isinstance(item, dk.ReconciliationReceipt) for item in outcome) == 1
    assert (
        sum(isinstance(item, dk.MaintenanceError) and item.code == "stale" for item in outcome) == 1
    )
    winner = (await host.inspect()).hold
    assert winner is not None
    assert winner.receipt in outcome
    _check_gates(hold=winner, work=work, wrong=attempts)
    withdrawn = await host.set_work_binding(expected=winner, binding=None)
    with pytest.raises(dk.MaintenanceError, match="current hold"):
        _ = await host.reconcile(expected=winner, decision=replace(decision, identity="lost"))
    assert (await host.inspect()).hold == withdrawn
    active = await host.set_work_binding(expected=withdrawn, binding=work)
    _ = await host.reconcile(
        expected=active, decision=replace(decision, identity="uncertain", unknown="unresolved")
    )
    final_check = (await host.inspect()).hold
    assert final_check is not None
    assert not final_check.applies
    spent = await host.reconcile(
        expected=final_check, decision=replace(decision, identity="consumed", later="spent")
    )
    seen = (await host.inspect()).hold
    assert seen is not None
    assert seen.receipt == spent
    assert not seen.applies
    with pytest.raises(dk.MaintenanceError):
        _ = await host.reconcile(expected=seen, decision=replace(decision, identity="replenish"))
    assert (await host.inspect()).hold == seen


def _check_gates(
    *, hold: dk.RestoredHold, work: dk.WorkBinding, wrong: tuple[dk.WorkBinding, ...]
) -> None:
    for boundary in ("managed", "custom"):
        for operation in ("new", "retry", "continuation"):
            assert hold.eligible(
                work=work,
                boundary=boundary,
                operation=operation,
                authorized=True,
                policy_allows=True,
                allowance_remaining=True,
            )
            for other in wrong:
                assert not hold.eligible(
                    work=other,
                    boundary=boundary,
                    operation=operation,
                    authorized=True,
                    policy_allows=True,
                    allowance_remaining=True,
                )
            for grant, policy, allowance in (
                (False, True, True),
                (True, False, True),
                (True, True, False),
            ):
                assert not hold.eligible(
                    work=work,
                    boundary=boundary,
                    operation=operation,
                    authorized=grant,
                    policy_allows=policy,
                    allowance_remaining=allowance,
                )


def _records(path: Path, /) -> dict[str, tuple[str, ...]]:
    """Compare every stored field, using neither the maintenance digest nor its registry."""
    result: dict[str, tuple[str, ...]] = {}
    with closing(sqlite3.connect(database=path.as_uri() + "?mode=ro", uri=True)) as db:
        tables: list[tuple[str]] = db.execute(
            "SELECT name FROM sqlite_schema WHERE type='table'"
        ).fetchall()
        for (name,) in tables:
            if name == "dk_restore":
                continue
            assert name.isidentifier()
            records: list[tuple[object, ...]] = db.execute(f'SELECT * FROM "{name}"').fetchall()  # noqa: S608 - Identifier checked above in a controlled fixture.
            result[name] = tuple(
                sorted(
                    sha256(repr(row).encode()).hexdigest()
                    for row in records
                    if not (name == "dk_record_format" and row[0] == "restoration")
                )
            )
    return result


def _no_host_material(root: Path, /) -> None:
    for value in _tree(root).values():
        assert b"fixture-host-key" not in value
        assert b"fixture-credential" not in value


async def test_live_dispatch_claim_and_later_send(tmp_path: Path) -> None:
    config = dk.ClientConfiguration(base_dir=tmp_path)
    model, _ = await create_discovery_workspace(path=tmp_path, gateway=None)
    db = tmp_path / ".domain-kernel/state.sqlite3"
    access = WorkspaceInferenceAccess(
        resources=SQLiteUnitOfWorkFactory(settings=SQLiteSettings(path=db))
    )
    request = replace(
        make_request(name="terms", text="One part.", scope="Parts", arm="local"), scope=model.scope
    )
    maintenance = dk.WorkspaceMaintenance(config=config)
    first = await access.reserve(request=request, key="fixture")
    with pytest.raises(dk.MaintenanceError, match="Stop other writers"):
        _ = await maintenance.inspect()
    await access.resolve(attempt=first)
    backup = tmp_path / "sealed"
    receipt = await _backup(config=config, path=backup)
    before = _records(db)
    later = await access.reserve(request=request, key="after-capture")
    assert _records(db)["dk_operation"] != before["dk_operation"]
    recovered = tmp_path / "recovered"
    pending = await maintenance.restore(
        backup=backup, receipt=receipt, target=maintenance.compatibility(), destination=recovered
    )
    await _verify(pending=pending, receipt=receipt)
    assert _records(recovered / "state.sqlite3") == before
    hold = (await dk.WorkspaceMaintenance(config=_installed(recovered)).inspect()).hold
    assert hold is not None
    assert not hold.applies
    assert hold.receipt is None
    await access.resolve(attempt=later)


async def test_moved_parent_or_changed_record_cannot_publish(tmp_path: Path) -> None:
    config = await _fixture(tmp_path)
    maintenance = dk.WorkspaceMaintenance(config=config)
    backup = tmp_path / "backup"
    receipt = await _backup(config=config, path=backup)
    parent = tmp_path / "operator"
    parent.mkdir()
    destination = parent / "copy"
    pending = await maintenance.restore(
        backup=backup, receipt=receipt, target=maintenance.compatibility(), destination=destination
    )
    displaced = await asyncio.to_thread(parent.rename, tmp_path / "previous")
    parent.mkdir()
    await _verify(pending=pending, receipt=receipt, refusal="destination")
    assert not list(parent.iterdir())
    assert _tree(displaced)
    current = await maintenance.restore(
        backup=backup, receipt=receipt, target=maintenance.compatibility(), destination=destination
    )
    with closing(sqlite3.connect(database=Path(current.stage.path) / "state.sqlite3")) as writer:
        _ = writer.execute("UPDATE dk_project SET display_name='Changed'")
        writer.commit()
    await _verify(pending=current, receipt=receipt, refusal="integrity")
    assert not destination.exists()
    assert await asyncio.to_thread(Path(current.stage.path).exists)
    fresh = await maintenance.restore(
        backup=backup, receipt=receipt, target=maintenance.compatibility(), destination=destination
    )
    await _verify(pending=fresh, receipt=receipt)
    marker = destination / ".dk-install"
    marker.unlink()
    assert (await dk.Client(config=_installed(destination)).inspect_database()).status != "ready"
    with pytest.raises(dk.MaintenanceError):
        _ = await dk.WorkspaceMaintenance(config=_installed(destination)).inspect()


@pytest.mark.parametrize("damage", ["generation", "version", "missing", "extra"])
async def test_unknown_family_combination_has_no_upgrade(tmp_path: Path, damage: str) -> None:
    config = await _fixture(tmp_path)
    db = tmp_path / "original/.domain-kernel/state.sqlite3"
    statements = {
        "generation": "UPDATE dk_record_format SET generation='WS-2'",
        "version": "UPDATE dk_record_format SET version=version+1 WHERE family='bundle'",
        "missing": "DELETE FROM dk_record_format WHERE family='bundle'",
        "extra": "INSERT INTO dk_record_format VALUES('unknown','WS-1',1)",
    }
    with closing(sqlite3.connect(database=db)) as writer:
        _ = writer.execute(statements[damage])
        writer.commit()
    before = _tree(db.parent)
    with pytest.raises(dk.MaintenanceError, match="compatible"):
        _ = await dk.WorkspaceMaintenance(config=config).inspect()
    assert _tree(db.parent) == before


async def test_disk_full_does_not_seal_or_expose_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = await _fixture(tmp_path)
    source = tmp_path / "original"
    expected = _tree(source)
    backup = tmp_path / "backup"

    def full(*, source: Path, target: Path, expected: str) -> None:
        assert expected.startswith("sha256:")
        assert target.name == "state.sqlite3"
        raise OSError(errno.ENOSPC, "private-detail", str(source))

    with monkeypatch.context() as patch:
        patch.setattr(archive, "copy", full)
        with pytest.raises(dk.MaintenanceError, match="space") as failure:
            _ = await _backup(config=config, path=backup)
        assert "private-detail" not in str(failure.value)
        assert str(source) not in str(failure.value)
    assert not backup.exists()
    assert _tree(source) == expected
    _ = await _backup(config=config, path=backup)


async def test_storage_and_cancellation_drain_the_owned_copy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    config = await _fixture(tmp_path)
    source = tmp_path / "original"
    operator = dk.WorkspaceMaintenance(config=config)
    expected = _tree(source)
    backup = tmp_path / "backup"
    receipt = await _backup(config=config, path=backup)
    saved = _tree(backup)
    original_copy = storage.copy
    entered = Event()
    release = Event()
    completed = Event()

    def delayed(*, source: Path, target: Path, expected: str) -> None:
        original_copy(source=source, target=target, expected=expected)
        if target.name == "state.sqlite3":
            entered.set()
            assert release.wait(timeout=15)
            completed.set()

    async def restore(destination: Path, /) -> dk.PendingRestore:
        return await operator.restore(
            backup=backup, receipt=receipt, target=operator.compatibility(), destination=destination
        )

    final = tmp_path / "cancelled"
    with monkeypatch.context() as patch:
        patch.setattr(archive, "copy", delayed)
        task = asyncio.create_task(restore(final))
        assert await asyncio.to_thread(entered.wait, 15)
        assert task.cancel()
        release.set()
        with pytest.raises(asyncio.CancelledError):
            _ = await task
        assert completed.is_set()

    def denied(*, source: Path, target: Path, expected: str) -> None:
        if target.name != "state.sqlite3":
            raise PermissionError
        original_copy(source=source, target=target, expected=expected)

    with monkeypatch.context() as patch:
        patch.setattr(archive, "copy", denied)
        with pytest.raises(dk.MaintenanceError, match="storage"):
            _ = await restore(final)
    assert not final.exists()
    incomplete = await asyncio.to_thread(lambda: tuple(tmp_path.glob(".dk-pending-*")))
    assert len(incomplete) == len(("cancelled", "denied"))
    for path in incomplete:
        client = dk.Client(config=_installed(path))
        assert (await client.inspect_database()).status != "ready"
        with pytest.raises(dk.DatabaseCompatibilityError):
            await client.initialize_database()
    retry = await restore(tmp_path / "retry")
    await _verify(pending=retry, receipt=receipt)
    assert all(path.exists() for path in incomplete)
    assert _tree(backup) == saved
    assert _tree(source) == expected


async def test_recheck_before_sealing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    config = await _fixture(tmp_path)
    backup = tmp_path / "backup"
    db = tmp_path / "original/.domain-kernel/state.sqlite3"
    artifact = next((db.parent / "artifacts/sources").glob("*/*"))
    previous = artifact.read_bytes()
    sealed = archive.archive

    async def mutate(
        *, root: Path, receipt: dk.BackupReceipt, flush: bool, policy: dk.DocumentCopyPolicy
    ) -> Manifest:
        result = await sealed(root=root, receipt=receipt, flush=flush, policy=policy)
        with (
            closing(sqlite3.connect(database=db, timeout=0)) as writer,
            pytest.raises(sqlite3.OperationalError, match="locked"),
        ):
            _ = writer.execute("BEGIN IMMEDIATE")
        _ = artifact.write_bytes(b"changed")
        return result

    with monkeypatch.context() as patch:
        patch.setattr(operations, "archive", mutate)
        with pytest.raises(dk.MaintenanceError):
            _ = await _backup(config=config, path=backup)
    assert not backup.exists()
    _ = artifact.write_bytes(previous)
    with closing(sqlite3.connect(database=db, timeout=0)) as writer:
        _ = writer.execute("BEGIN IMMEDIATE")
        writer.rollback()
    _ = await _backup(config=config, path=backup)


@pytest.mark.parametrize("required", [True, False])
async def test_receiving_policy_is_checked_by_each_process(
    tmp_path: Path, *, required: bool
) -> None:
    config = dk.ClientConfiguration(base_dir=tmp_path / "original")
    project = await dk.Client(config=config, actor="operator").create_project(name="depot")
    _ = (tmp_path / "original/terms.pdf").write_bytes(b"%PDF-1.7\n%terms\n%%EOF")
    _ = await project.ingest_source(
        name="terms",
        source=dk.PDF(path="terms.pdf"),
        retain_original=None if required else dk.CopyTo(store="artifacts"),
    )
    backup = tmp_path / "sealed"
    receipt = await _backup(config=config, path=backup)
    host = dk.WorkspaceMaintenance(config=config)
    current = (
        dk.DataRetentionPolicy.archive() if required else dk.DataRetentionPolicy.confidential()
    )
    recipient = dk.WorkspaceMaintenance(config=dk.ClientConfiguration(retention=current))
    final = tmp_path / "destination"
    before = _tree(tmp_path)
    with pytest.raises(dk.MaintenanceError, match="copy policy"):
        _ = await recipient.restore(
            backup=backup, receipt=receipt, target=host.compatibility(), destination=final
        )
    assert _tree(tmp_path) == before
    pending = await host.restore(
        backup=backup, receipt=receipt, target=host.compatibility(), destination=final
    )
    before = _tree(tmp_path)
    await _verify(
        pending=pending, receipt=receipt, refusal="retention", policy=current.document_copies
    )
    assert not final.exists()
    assert _tree(tmp_path) == before
    await _verify(pending=pending, receipt=receipt)


async def test_cold_journal_allows_readback_without_source_recovery(tmp_path: Path) -> None:
    config = await _fixture(tmp_path)
    root = tmp_path / "original"
    database = root / ".domain-kernel" / "state.sqlite3"
    journal = database.with_name("state.sqlite3-journal")
    host = dk.WorkspaceMaintenance(config=config)
    expected = await host.inspect()
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-I",
        "-c",
        """
import os, sqlite3, sys
connection = sqlite3.connect(database=sys.argv[1])
connection.execute("UPDATE dk_project SET display_name = 'Uncommitted'")
os._exit(0)
""",
        str(database),
    )
    assert await process.wait() == 0
    assert journal.read_bytes().startswith(bytes(12))
    before = _tree(root)
    assert (await host.inspect()).origin == expected.origin
    assert _tree(root) == before

    # A nonzero journal header may require recovery. Never replay it on the source.
    cold = journal.read_bytes()
    for damaged in (
        bytes.fromhex("d9d505f920a163d7") + cold[8:],
        cold[:16] + bytes(4) + cold[20:],
        cold[:20] + bytes(4) + cold[24:],
        cold[:24] + bytes(4) + cold[28:],
        cold[:-1],
    ):
        _ = journal.write_bytes(damaged)
        suspect = _tree(root)
        with pytest.raises(dk.MaintenanceError) as failure:
            _ = await host.inspect()
        assert failure.value.code == "integrity"
        assert _tree(root) == suspect


async def test_restored_receipts_need_no_private_key_or_reader(tmp_path: Path) -> None:
    root = tmp_path / "source"
    config = dk.ClientConfiguration(base_dir=root)
    provider = V23Gateway()
    model, source = await create_discovery_workspace(path=root, gateway=provider)
    result = await model.discover(sources=[source], idempotency_key="backup")
    history = await model.get_discovery_history(run_id=result.id)
    (invocation,) = history.invocations
    assert invocation.requests
    assert all(req.attempts for req in invocation.requests)
    count = len(provider.requests)
    backup = tmp_path / "backup"
    receipt = await _backup(config=config, path=backup)
    assert all("receipt-key" not in name for name in _tree(backup))
    maintenance = dk.WorkspaceMaintenance(config=config)
    target = maintenance.compatibility()
    assert ("discovery_run", 5) in target.families
    destination = tmp_path / "restored"
    pending = await maintenance.restore(
        backup=backup, receipt=receipt, target=target, destination=destination
    )
    _ = root.rename(tmp_path / "original-offline")
    await _verify(pending=pending, receipt=receipt)
    installed = _installed(destination)
    client = dk.Client(actor="editor", config=installed)
    project = await client.get_project(name="recruitment")
    restored = await project.get_model(name="locators")
    assert await restored.get_discovery_history(run_id=result.id) == history
    assert not (destination / ".domain-kernel/inference").exists()
    assert len(provider.requests) == count
    hold = (await dk.WorkspaceMaintenance(config=installed).inspect()).hold
    assert hold is not None
    assert not hold.applies
