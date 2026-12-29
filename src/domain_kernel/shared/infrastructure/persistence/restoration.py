"""Check the registered SQLite restoration family and fold its append-only history."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from pydantic import TypeAdapter
from sqlalchemy import Integer, LargeBinary, column, select, table

from domain_kernel.diagnostics import DatabaseCompatibilityError
from domain_kernel.maintenance.contracts import (
    MaintenanceError,
    ReconciliationDecision,
    ReconciliationReceipt,
    RestoredHold,
    WorkBinding,
)
from domain_kernel.shared.hashing import Hashing
from domain_kernel.shared.infrastructure.persistence.catalog_fields import incompatible

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncConnection


@dataclass(frozen=True, slots=True, kw_only=True)
class Installation:
    """Bind the recovered state to the actual directory and database selected for it."""

    origin: str
    snapshot: str
    destination: str
    manifest: str
    address: str
    creator: int
    stores: tuple[tuple[str, str], ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class Change:
    """The host must attest registration separately from any resolution."""

    action: Literal["binding", "decision"]
    destination: str
    version: int
    actor: str
    binding: WorkBinding | None
    decision: ReconciliationDecision | None


_ENTRY = TypeAdapter(Installation | Change)


def encode(item: Installation | Change, /) -> bytes:
    """Serialize a validated, closed entry in the restoration family."""
    try:
        data = _ENTRY.dump_json(item, warnings="error")
        decoded = _ENTRY.validate_json(data, strict=True)
    except ValueError:
        raise MaintenanceError(reason="integrity") from None
    if decoded != item:
        raise MaintenanceError(reason="authority")
    return data


def address(*, database: Path, final: Path) -> str:
    """Identify installation by final path and both filesystem objects, even before rename."""
    folder = database.parent.stat()
    file = database.lstat()
    return Hashing.hash_json(
        value=(str(final), folder.st_dev, folder.st_ino, file.st_dev, file.st_ino)
    ).value


def _advance(*, current: RestoredHold, change: Change) -> RestoredHold:
    if (
        current.destination != change.destination
        or current.version + 1 != change.version
        or not change.actor.strip()
    ):
        raise MaintenanceError(reason="stale")
    work = change.binding
    if work is not None and (
        work.actor != change.actor
        or work.destination != current.destination
        or not work.intent.strip()
        or not work.authority.strip()
        or type(work.revision) is not int
        or work.revision < 1
    ):
        raise MaintenanceError(reason="authority")
    if change.action == "binding" and change.decision is None:
        return replace(
            current,
            version=change.version,
            binding=work,
            reason="registration_missing" if work is None else "reconciliation_required",
            applies=False,
        )
    decision = change.decision
    if (
        change.action != "decision"
        or decision is None
        or work is None
        or (
            not decision.identity.strip()
            or decision.origin != current.origin
            or decision.snapshot != current.snapshot
            or decision.work != work
            or current.binding != work
        )
    ):
        raise MaintenanceError(reason="authority")
    applies = decision.later == "accounted" and decision.unknown in ("excluded", "deduplicated")
    return replace(
        current,
        version=change.version,
        receipt=ReconciliationReceipt(decision=decision, version=change.version),
        applies=applies,
        reason="requires_execution_grant" if applies else "resolve_effects_or_spent_allowance",
    )


@dataclass(frozen=True, slots=True, kw_only=True)
class History:
    """Reconstruct host registration independently of the submitted decision."""

    installation: Installation | None = None
    hold: RestoredHold | None = None
    digests: tuple[str, ...] = ()
    scopes: tuple[tuple[str, str], ...] = ()
    decisions: frozenset[str] = frozenset()
    spent: frozenset[WorkBinding] = frozenset()

    def append(self, item: Installation | Change, /) -> History:
        """Validate one event against the exact preceding state."""
        digest = Hashing.hash_bytes(content=encode(item)).value
        if isinstance(item, Installation):
            if (
                not all(
                    (
                        item.origin,
                        item.snapshot,
                        item.destination,
                        item.manifest,
                        item.address,
                        item.stores,
                    )
                )
                or item.creator <= 0
            ):
                raise MaintenanceError(reason="integrity")
            return History(
                installation=item,
                scopes=(*self.scopes, *item.stores),
                hold=RestoredHold(
                    origin=item.origin,
                    snapshot=item.snapshot,
                    destination=item.destination,
                    version=0,
                    binding=None,
                    receipt=None,
                    reason="registration_missing",
                    applies=False,
                ),
                digests=(*self.digests, digest),
            )
        if self.hold is None:
            raise MaintenanceError(reason="integrity")
        decisions = self.decisions
        spent = self.spent
        if item.decision is not None:
            if item.decision.later == "spent":
                spent = spent | {item.decision.work}
            elif item.decision.work in spent and item.decision.later == "accounted":
                raise MaintenanceError(reason="authority")
            if item.decision.identity in decisions:
                raise MaintenanceError(reason="stale")
            decisions = decisions | {item.decision.identity}
        return replace(
            self,
            hold=_advance(current=self.hold, change=item),
            digests=(*self.digests, digest),
            decisions=decisions,
            spent=spent,
        )

    @staticmethod
    async def _load(*, connection: AsyncConnection, check_location: bool) -> History:
        """Reject a missing, malformed, transplanted or reordered entry on reopen."""
        result = History()
        sequence = column("sequence", Integer)
        entry = column("entry", LargeBinary)
        records = table("dk_restore", sequence, entry)
        rows = await connection.execute(
            select(sequence, entry).select_from(records).order_by(sequence)
        )
        for index, (position, raw) in enumerate(rows, 1):
            if position != index:
                raise ValueError
            item = _ENTRY.validate_json(
                TypeAdapter(bytes).validate_python(raw, strict=True), strict=True
            )
            if encode(item) != raw:
                raise ValueError
            result = result.append(item)
        if result.installation is None:
            raise ValueError
        if check_location:
            path = _path(connection)
            if not await asyncio.to_thread(
                _installed, path=path, expected=result.installation.address
            ):
                raise ValueError
        return result

    @staticmethod
    async def read(*, connection: AsyncConnection, check_location: bool) -> History:
        """Reject a missing, malformed, transplanted or reordered entry on reopen."""
        try:
            return await History._load(connection=connection, check_location=check_location)
        except (ValueError, TypeError, MaintenanceError, OSError):
            raise DatabaseCompatibilityError(
                inspection=incompatible(
                    reason="Check the original verified installation and its restoration history.",
                    family="restoration",
                )
            ) from None


def _path(connection: AsyncConnection, /) -> Path:
    return Path.from_uri(connection.engine.url.database or "")


def _installed(*, path: Path, expected: str) -> bool:
    marker = path.parent / ".dk-install"
    return (
        path.name == "state.sqlite3"
        and address(database=path, final=path.parent) == expected
        and not marker.is_symlink()
        and marker.is_file()
        and marker.lstat().st_nlink == 1
        and marker.read_bytes() == expected.encode()
    )


async def check_registration(*, connection: AsyncConnection, restored: bool) -> None:
    """An installation marker and its SQLite history must agree on every ordinary open."""
    options = connection.sync_connection
    scratch = options is not None and options.get_execution_options().get("dk_maintenance_image")
    if restored:
        _ = await History.read(connection=connection, check_location=not scratch)
    elif not scratch and await asyncio.to_thread(_path(connection).with_name(".dk-install").exists):
        raise DatabaseCompatibilityError(
            inspection=incompatible(reason="Restore the registered history.")
        )
