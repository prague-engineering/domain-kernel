"""Build and independently verify sealed backup trees and private installations."""

from __future__ import annotations

import os
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import TYPE_CHECKING

from domain_kernel.maintenance.contracts import BackupReceipt, MaintenanceError, RestoredHold
from domain_kernel.maintenance.inventory import (
    MANIFEST_CODEC,
    Inventory,
    Manifest,
    Stores,
    compatibility,
    measure,
    validate_origin,
)
from domain_kernel.maintenance.snapshot import run_io
from domain_kernel.maintenance.storage import (
    BACKUP,
    IMAGE,
    MANIFEST,
    MARKER,
    copy,
    digest,
    location,
    store_file,
    uniform_tree,
    write,
)
from domain_kernel.shared.hashing import Hashing
from domain_kernel.shared.infrastructure.persistence.database_completion import DatabaseCompletion
from domain_kernel.shared.infrastructure.persistence.restoration import (
    History,
    Installation,
    address,
    encode,
)
from domain_kernel.shared.infrastructure.persistence.workspace_format import (
    GENERATION,
    RESTORATION,
    RESTORE_TABLE,
)
from domain_kernel.shared.infrastructure.sqlite_database import SQLiteDatabase

if TYPE_CHECKING:
    from domain_kernel.configuration import DocumentCopyPolicy
    from domain_kernel.diagnostics import DatabaseInspection
    from domain_kernel.maintenance.contracts import PendingRestore


async def inspect_image(image: Path, /) -> tuple[DatabaseInspection, History]:
    """Reuse the ordinary closed WS-1 catalog, codecs, references and integrity checks."""
    engine = SQLiteDatabase.create_engine(
        path=image, timeout=0, create=False, inspect_only=True
    ).execution_options(dk_maintenance_image=True)
    try:
        report = await SQLiteDatabase.inspect(engine=engine)
        if RESTORATION not in report.record_versions:
            return report, History()
        async with engine.begin() as connection:
            return report, await History.read(connection=connection, check_location=False)
    finally:
        await DatabaseCompletion.finish(engine.dispose())


def layout(*, root: Path, inventory: Inventory) -> Stores:
    """Map named stores to distinct opaque directories, including currently empty stores."""
    return tuple(
        (name, root / "stores" / str(index)) for index, (name, _) in enumerate(inventory.stores)
    )


def _tree(*, root: Path, inventory: Inventory, backup: bool, flush: bool) -> None:
    files = {IMAGE, *(f"stores/{index}/{key}" for index, key, _ in inventory.files)}
    files.update((MANIFEST, BACKUP) if backup else (MARKER,))
    uniform_tree(root=root, files=files, stores=len(inventory.stores), flush=flush)


def populate(
    *, source: Path, stores: Stores, stage: Path, manifest: Manifest, backup: bool
) -> None:
    """Make private copies of only the files selected from the database."""
    write(path=stage / (BACKUP if backup else MARKER), content=b"backup" if backup else b"pending")
    copy(source=source, target=stage / IMAGE, expected=manifest.image)
    (stage / "stores").mkdir(mode=0o700)
    for _, root in layout(root=stage, inventory=manifest.inventory):
        root.mkdir(mode=0o700)
    for index, key, expected in manifest.inventory.files:
        target = store_file(root=stage / "stores" / str(index), key=key)
        folder = stage / "stores" / str(index)
        for part in target.relative_to(folder).parts[:-1]:
            folder /= part
            folder.mkdir(mode=0o700, exist_ok=True)
        copy(source=store_file(root=stores[index][1], key=key), target=target, expected=expected)
    if backup:
        write(path=stage / MANIFEST, content=MANIFEST_CODEC.dump_json(manifest))


def read_manifest(*, root: Path, receipt: BackupReceipt) -> Manifest:
    """Authenticate all manifest bytes before interpreting a single file reference."""
    validate_origin(receipt.origin)
    _ = location(root)
    _ = location(root / BACKUP, file=True)
    if digest(root / MANIFEST) != receipt.manifest:
        raise MaintenanceError(reason="integrity")
    data = (root / MANIFEST).read_bytes()
    item = MANIFEST_CODEC.validate_json(data, strict=True)
    if item.target != compatibility():
        raise MaintenanceError(reason="incompatible")
    if (
        Hashing.hash_bytes(content=data).value != receipt.manifest
        or MANIFEST_CODEC.dump_json(item) != data
        or item.origin != receipt.origin.identity
        or item.snapshot != receipt.snapshot
        or digest(root / IMAGE) != item.image
        or (root / BACKUP).read_bytes() != b"backup"
    ):
        raise MaintenanceError(reason="integrity")
    _tree(root=root, inventory=item.inventory, backup=True, flush=False)
    return item


async def archive(
    *, root: Path, receipt: BackupReceipt, policy: DocumentCopyPolicy, flush: bool = False
) -> Manifest:
    """Require the sealed physical image as well as an independently readable inventory."""
    item = await run_io(lambda: read_manifest(root=root, receipt=receipt))
    _, history = await inspect_image(root / IMAGE)
    actual = await run_io(
        lambda: measure(
            image=root / IMAGE,
            stores=layout(root=root, inventory=item.inventory),
            history=history,
            policy=policy,
            captured=item.inventory,
        )
    )
    if actual != item.inventory or actual.digest() != receipt.origin.inventory:
        raise MaintenanceError(reason="integrity")
    if flush:
        await run_io(lambda: _tree(root=root, inventory=actual, backup=True, flush=True))
    return item


def _installation(*, root: Path, pending: PendingRestore, manifest: Manifest) -> Installation:
    return Installation(
        origin=manifest.origin,
        snapshot=manifest.snapshot,
        destination=pending.instance,
        manifest=pending.receipt.manifest,
        address=address(database=root / IMAGE, final=Path(pending.destination)),
        creator=pending.creator,
        stores=manifest.inventory.stores,
    )


def install(*, pending: PendingRestore, manifest: Manifest) -> None:
    """Append a fresh held installation without modifying any captured business row."""
    root = Path(pending.stage.path)
    initial = _installation(root=root, pending=pending, manifest=manifest)
    with (
        closing(sqlite3.connect(database=(root / IMAGE).as_uri() + "?mode=rw", uri=True)) as db,
        db,
    ):
        _ = db.execute("PRAGMA trusted_schema=OFF")
        _ = db.execute("BEGIN IMMEDIATE")
        if not manifest.inventory.history:
            _ = db.execute(RESTORE_TABLE)
            _ = db.execute(
                "INSERT INTO dk_record_format VALUES(?,?,?)",
                (RESTORATION[0], GENERATION, RESTORATION[1]),
            )
        _ = db.execute(
            "INSERT INTO dk_restore(sequence,entry) VALUES (?,?)",
            (len(manifest.inventory.history) + 1, encode(initial)),
        )

    _tree(root=root, inventory=manifest.inventory, backup=False, flush=True)


def _begin_verification(*, root: Path) -> None:
    marker = root / MARKER
    if marker.read_bytes() != b"pending":
        raise MaintenanceError(reason="verification")
    # An interrupted verifier must never resume a partially checked stage.
    with marker.open("wb") as stream:
        _ = stream.write(b"checking")
        stream.flush()
        os.fsync(stream.fileno())


async def independently_read(
    *,
    root: Path,
    manifest: Manifest,
    pending: PendingRestore,
    installed: bool,
    policy: DocumentCopyPolicy,
) -> RestoredHold:
    """Compare preserved records independently from the new hold and installation binding."""
    await run_io(lambda: _tree(root=root, inventory=manifest.inventory, backup=False, flush=False))
    _, history = await inspect_image(root / IMAGE)
    expected = await run_io(lambda: _installation(root=root, pending=pending, manifest=manifest))
    if (
        history.installation != expected
        or not history.hold
        or history.hold.version != 0
        or history.hold.applies
        or history.digests[:-1] != manifest.inventory.history
    ):
        raise MaintenanceError(reason="verification")
    if not installed:
        await run_io(lambda: _begin_verification(root=root))
    actual = await run_io(
        lambda: measure(
            image=root / IMAGE,
            stores=layout(root=root, inventory=manifest.inventory),
            history=history,
            policy=policy,
            restored=True,
            captured=manifest.inventory,
        )
    )
    if actual != manifest.inventory:
        raise MaintenanceError(reason="integrity")

    def finish() -> None:
        marker = root / MARKER
        if installed:
            if marker.read_bytes() != expected.address.encode():
                raise MaintenanceError(reason="verification")
        else:
            if marker.read_bytes() != b"checking":
                raise MaintenanceError(reason="verification")
            _ = marker.write_bytes(expected.address.encode())
        _tree(root=root, inventory=actual, backup=False, flush=True)

    await run_io(finish)
    return history.hold
