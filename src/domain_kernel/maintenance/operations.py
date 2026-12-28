"""Coordinate offline maintenance. Publication and selection are distinct actions."""

from __future__ import annotations

import os
import sqlite3
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING, final
from uuid import uuid4

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from domain_kernel.configuration import ClientConfiguration, FilesystemStore, SQLite, Storage
from domain_kernel.diagnostics import DatabaseCompatibilityError
from domain_kernel.maintenance.archive import (
    archive,
    independently_read,
    inspect_image,
    install,
    layout,
    populate,
)
from domain_kernel.maintenance.contracts import (
    BackupReceipt,
    MaintenanceError,
    PendingRestore,
    VerifiedWorkspace,
    WorkspaceInspection,
)
from domain_kernel.maintenance.inventory import (
    MANIFEST_CODEC,
    Manifest,
    compatibility,
    identify,
    measure,
    validate_origin,
)
from domain_kernel.maintenance.snapshot import Snapshot, run_io
from domain_kernel.maintenance.storage import (
    BACKUP,
    IMAGE,
    MARKER,
    PENDING,
    digest,
    directory,
    location,
    publish,
    selected,
    separate,
    stage,
)
from domain_kernel.shared.errors.domain_kernel_error import DomainKernelError
from domain_kernel.shared.hashing import Hashing
from domain_kernel.shared.infrastructure.persistence.database_completion import DatabaseCompletion
from domain_kernel.shared.infrastructure.persistence.restoration import (
    Change,
    History,
    address,
    encode,
)
from domain_kernel.shared.infrastructure.persistence.sqlalchemy_transaction import (
    SqlAlchemyTransaction,
)
from domain_kernel.shared.infrastructure.sqlite_database import SQLiteDatabase

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Generator

    from domain_kernel.maintenance.contracts import (
        MaintenanceWindow,
        ReconciliationDecision,
        RestoredHold,
        WorkBinding,
        WorkspaceOrigin,
        WorkspaceTarget,
    )
    from domain_kernel.maintenance.inventory import Inventory, Stores


@contextmanager
def _translated() -> Generator[None]:
    try:
        yield
    except MaintenanceError:
        raise
    except DatabaseCompatibilityError as error:
        raise MaintenanceError(reason="busy" if error.retryable else "incompatible") from None
    except (OSError, SQLAlchemyError):
        raise MaintenanceError(reason="storage") from None
    except (ValueError, TypeError, LookupError, sqlite3.Error, DomainKernelError, AttributeError):
        raise MaintenanceError(reason="integrity") from None


def _target(target: WorkspaceTarget, /) -> None:
    if target != compatibility():
        raise MaintenanceError(reason="incompatible")


@dataclass(frozen=True, slots=True, kw_only=True)
class Capture:
    """A validated image with its source writer fence still held."""

    inspection: WorkspaceInspection
    inventory: Inventory
    image: Path
    history: History
    reader: Snapshot


def _configuration(
    *, root: Path, manifest: Manifest, config: ClientConfiguration
) -> ClientConfiguration:
    stores = tuple(
        FilesystemStore(name=name, root=folder.relative_to(root))
        for name, folder in layout(root=root, inventory=manifest.inventory)
    )
    return ClientConfiguration(
        base_dir=root,
        database=SQLite(path=IMAGE),
        storage=Storage(artifact_store=stores[0], additional_stores=stores[1:]),
        authorization=config.authorization,
        retention=config.retention,
        inference=config.inference,
    )


@final
class Maintenance:
    """One local operation with no inference, readers, secret resolution or remote access."""

    def __init__(self, *, config: ClientConfiguration, actor: str | None, base: Path) -> None:
        """Resolve configuration lexically. Restore never needs the original files."""
        if not isinstance(config.database, SQLite):
            raise MaintenanceError(reason="unsupported")
        stores: list[tuple[str, Path]] = []
        for store in (config.storage.artifact_store, *config.storage.additional_stores):
            if not isinstance(store, FilesystemStore):
                raise MaintenanceError(reason="unsupported")
            stores.append((store.name, base / store.root))
        self.config = config
        self.database = base / config.database.path
        self.stores: Stores = tuple(stores)
        self.actor = actor

    def _source(self, expected: WorkspaceOrigin | None, /) -> None:
        path = self.database
        if any(part.startswith(PENDING) for part in path.parts) or os.path.lexists(
            path.parent / BACKUP
        ):
            raise MaintenanceError(reason="verification")
        if expected is not None:
            validate_origin(expected)
        database = location(path, file=True)
        roots = tuple((name, location(root, absent=True)) for name, root in self.stores)
        if expected is not None and (expected.database != database or expected.stores != roots):
            raise MaintenanceError(reason="source_changed")

    def _measure(self, *, image: Path, history: History) -> Inventory:
        installation = history.installation
        marker = self.database.parent / MARKER
        if installation:
            _ = location(marker, file=True)
            if (
                installation.address != address(database=self.database, final=self.database.parent)
                or marker.read_bytes() != installation.address.encode()
            ):
                raise MaintenanceError(reason="verification")
        elif os.path.lexists(marker):
            raise MaintenanceError(reason="verification")
        return measure(
            image=image,
            stores=self.stores,
            history=history,
            policy=self.config.retention.document_copies,
        )

    @asynccontextmanager
    async def _capture(
        self, *, expected: WorkspaceInspection | None = None
    ) -> AsyncGenerator[Capture]:
        await run_io(lambda: self._source(expected.origin if expected else None))
        with TemporaryDirectory(prefix="dk-inspection-") as folder:
            image = Path(folder) / IMAGE
            async with Snapshot.open(source=self.database, image=image) as reader:
                report, history = await inspect_image(image)
                inventory = await run_io(lambda: self._measure(image=image, history=history))
                origin = await run_io(
                    lambda: identify(
                        database=self.database, stores=self.stores, inventory=inventory
                    )
                )
                current = WorkspaceInspection(
                    database=report,
                    origin=origin,
                    token=expected.token if expected else uuid4().hex,
                    hold=history.hold,
                )
                if expected is not None and current != expected:
                    raise MaintenanceError(reason="source_changed")
                yield Capture(
                    inspection=current,
                    inventory=inventory,
                    image=image,
                    reader=reader,
                    history=history,
                )

    async def inspect(self) -> WorkspaceInspection:
        """Return a measured source or held instance."""
        with _translated():
            async with self._capture() as capture:
                await capture.reader.seal()
                return capture.inspection

    async def backup(
        self,
        *,
        expected: WorkspaceInspection,
        target: WorkspaceTarget,
        destination: Path,
        window: MaintenanceWindow,
    ) -> BackupReceipt:
        """Recheck the source at both ends of a private capture."""
        with _translated():
            _target(target)
            if (
                not window
                or not window.actor.strip()
                or (self.actor is not None and self.actor != window.actor)
                or window.exclusive is not True
                or window.quiescent is not True
                or not expected
                or not expected.token
                or window.inspection != expected.token
            ):
                raise MaintenanceError(reason="window")
            final = await run_io(destination.absolute)
            parent = await run_io(lambda: separate(destination=final, origin=expected.origin))
            async with self._capture(expected=expected) as capture:
                manifest = Manifest(
                    target=target,
                    origin=expected.origin.identity,
                    snapshot=uuid4().hex,
                    image=await run_io(lambda: digest(capture.image)),
                    inventory=capture.inventory,
                )
                receipt = BackupReceipt(
                    origin=expected.origin,
                    snapshot=manifest.snapshot,
                    manifest=Hashing.hash_bytes(content=MANIFEST_CODEC.dump_json(manifest)).value,
                )
                root = await run_io(lambda: stage(parent=parent))
                bound = location(root)
                await run_io(
                    lambda: populate(
                        source=capture.image,
                        stores=self.stores,
                        stage=root,
                        manifest=manifest,
                        backup=True,
                    )
                )
                _ = await archive(
                    root=root,
                    policy=self.config.retention.document_copies,
                    receipt=receipt,
                    flush=True,
                )
                final_inventory = await run_io(
                    lambda: measure(
                        image=capture.image,
                        stores=self.stores,
                        history=capture.history,
                        policy=self.config.retention.document_copies,
                    )
                )
                if (
                    await run_io(
                        lambda: identify(
                            database=self.database, stores=self.stores, inventory=final_inventory
                        )
                    )
                    != expected.origin
                ):
                    raise MaintenanceError(reason="source_changed")
                await capture.reader.seal()
                await run_io(lambda: publish(source=bound, parent=parent, destination=final))
                return receipt

    async def restore(
        self, *, backup: Path, receipt: BackupReceipt, target: WorkspaceTarget, destination: Path
    ) -> PendingRestore:
        """Stage a separate copy with a new and still held identity."""
        with _translated():
            _target(target)
            validate_origin(receipt.origin)
            root = await run_io(backup.absolute)
            bound = location(root)
            final = await run_io(destination.absolute)
            parent = separate(destination=final, origin=receipt.origin, backup=bound)
            manifest = await archive(
                root=root, policy=self.config.retention.document_copies, receipt=receipt
            )
            selected(path=root, expected=bound)
            path = await run_io(lambda: stage(parent=parent))
            pending = PendingRestore(
                backup=bound,
                parent=parent,
                stage=location(path),
                destination=str(final),
                instance=uuid4().hex,
                creator=os.getpid(),
                receipt=receipt,
            )
            await run_io(
                lambda: populate(
                    source=root / IMAGE,
                    stores=layout(root=root, inventory=manifest.inventory),
                    stage=path,
                    manifest=manifest,
                    backup=False,
                )
            )
            selected(path=root, expected=bound)
            selected(path=path, expected=pending.stage)
            await run_io(lambda: install(pending=pending, manifest=manifest))
            return pending

    async def verify(self, *, restore: PendingRestore, receipt: BackupReceipt) -> VerifiedWorkspace:
        """Verify the exact installation under exclusion, including on acknowledgment loss."""
        with _translated():
            if restore.creator == os.getpid() or restore.receipt != receipt:
                raise MaintenanceError(reason="verification")
            root = Path(restore.backup.path)
            selected(path=root, expected=restore.backup)
            final = Path(restore.destination)
            path = Path(restore.stage.path)
            if (
                not path.name.startswith(PENDING)
                or path.parent != final.parent
                or separate(
                    destination=final, origin=receipt.origin, backup=restore.backup, existing=True
                )
                != restore.parent
            ):
                raise MaintenanceError(reason="destination")
            manifest = await archive(
                root=root, policy=self.config.retention.document_copies, receipt=receipt
            )
            installed = not await run_io(lambda: os.path.lexists(path))
            candidate = final if installed else path
            if not await run_io(lambda: os.path.lexists(candidate)):
                raise MaintenanceError(reason="verification")
            selected(path=candidate, expected=replace(restore.stage, path=str(candidate)))
            config = _configuration(root=final, manifest=manifest, config=self.config)
            with (
                directory(candidate, lock=True),
                TemporaryDirectory(prefix="dk-verify-") as scratch,
            ):
                async with Snapshot.open(
                    source=candidate / IMAGE, image=Path(scratch) / IMAGE
                ) as reader:
                    hold = await independently_read(
                        root=candidate,
                        manifest=manifest,
                        pending=restore,
                        installed=installed,
                        policy=config.retention.document_copies,
                    )
                    selected(path=root, expected=restore.backup)
                    await reader.seal()
                    if installed:
                        selected(path=final.parent, expected=restore.parent)
                        selected(path=final, expected=replace(restore.stage, path=str(final)))
                        with directory(final.parent, lock=True) as fd:
                            os.fsync(fd)
                    else:
                        await run_io(
                            lambda: publish(
                                source=restore.stage, parent=restore.parent, destination=final
                            )
                        )
            return VerifiedWorkspace(config=config, hold=hold)

    async def change(
        self,
        *,
        expected: RestoredHold,
        binding: WorkBinding | None,
        decision: ReconciliationDecision | None,
    ) -> RestoredHold:
        """Append one event inside the same guarded writer used by business commands."""
        with _translated():
            if not self.actor or not self.actor.strip() or not expected:
                raise MaintenanceError(reason="authority")
            await run_io(lambda: self._source(None))
            if not await run_io((self.database.parent / MARKER).is_file):
                raise MaintenanceError(reason="stale")
            engine = SQLiteDatabase.create_engine(path=self.database, create=False, timeout=5)
            try:
                async with AsyncSession(
                    bind=engine, expire_on_commit=False, autobegin=False, close_resets_only=False
                ) as session:
                    writer = SqlAlchemyTransaction(
                        session=session,
                        clock=lambda: datetime.now(tz=UTC),
                        level=self.config.authorization.level,
                    )
                    async with writer.begin():
                        connection = await session.connection()
                        current = await History.read(connection=connection, check_location=True)
                        if current.hold != expected:
                            raise MaintenanceError(reason="stale")
                        change = Change(
                            action="binding" if decision is None else "decision",
                            destination=expected.destination,
                            version=expected.version + 1,
                            actor=self.actor,
                            binding=binding,
                            decision=decision,
                        )
                        result = current.append(change)
                        if result.hold is None:
                            raise MaintenanceError(reason="integrity")
                        _ = await connection.exec_driver_sql(
                            "INSERT INTO dk_restore(sequence,entry) VALUES (?,?)",
                            (len(current.digests) + 1, encode(change)),
                        )
                    return result.hold
            finally:
                await DatabaseCompletion.finish(engine.dispose())
