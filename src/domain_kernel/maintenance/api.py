"""Offline SQLite workspace maintenance. No runtime integrations or credential resolution."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import TYPE_CHECKING, final

from domain_kernel.maintenance.contracts import MaintenanceError

if TYPE_CHECKING:
    from domain_kernel.configuration import ClientConfiguration
    from domain_kernel.maintenance.contracts import (
        BackupReceipt,
        MaintenanceWindow,
        PendingRestore,
        ReconciliationDecision,
        ReconciliationReceipt,
        RestoredHold,
        VerifiedWorkspace,
        WorkBinding,
        WorkspaceInspection,
        WorkspaceTarget,
    )
    from domain_kernel.maintenance.operations import Maintenance


def _provided(decision: ReconciliationDecision | None, /) -> bool:
    # None is reserved for registration changes, never for a decision.
    return decision is not None


@final
class WorkspaceMaintenance:
    """Maintain an explicit local workspace without opening it at construction."""

    def __init__(self, *, config: ClientConfiguration, actor: str | None = None) -> None:
        """Capture a configuration and the independently identified host actor, if supplied."""
        self._config = config
        self._actor = actor
        self._base = (Path.cwd() / config.base_dir).absolute()

    @staticmethod
    def compatibility() -> WorkspaceTarget:
        """Return the catalog accepted by this installed maintenance reader."""
        if sys.platform not in {"darwin", "linux"}:
            raise MaintenanceError(reason="unsupported")
        from domain_kernel.maintenance.inventory import compatibility  # noqa: PLC0415 - Lazy persistence.

        return compatibility()

    def _owner(self) -> Maintenance:
        if sys.platform not in {"darwin", "linux"}:
            raise MaintenanceError(reason="unsupported")
        from domain_kernel.maintenance.operations import Maintenance  # noqa: PLC0415 - Lazy persistence.

        return Maintenance(config=self._config, actor=self._actor, base=self._base)

    async def inspect(self) -> WorkspaceInspection:
        """Measure committed records and managed files while the operator excludes writes."""
        return await self._owner().inspect()

    async def backup(
        self,
        *,
        expected: WorkspaceInspection,
        target: WorkspaceTarget,
        destination: Path,
        window: MaintenanceWindow,
    ) -> BackupReceipt:
        """Seal the inspected state. Keep the returned receipt outside the backup."""
        return await self._owner().backup(
            expected=expected, target=target, destination=destination, window=window
        )

    async def restore(
        self, *, backup: Path, receipt: BackupReceipt, target: WorkspaceTarget, destination: Path
    ) -> PendingRestore:
        """Stage a separate held copy without requiring access to the original."""
        return await self._owner().restore(
            backup=backup, receipt=receipt, target=target, destination=destination
        )

    async def verify(self, *, restore: PendingRestore, receipt: BackupReceipt) -> VerifiedWorkspace:
        """Independently verify and publish, or identify an already published installation."""
        return await self._owner().verify(restore=restore, receipt=receipt)

    async def set_work_binding(
        self, *, expected: RestoredHold, binding: WorkBinding | None
    ) -> RestoredHold:
        """Register current work or withdraw it with None. Neither grants execution."""
        return await self._owner().change(expected=expected, binding=binding, decision=None)

    async def reconcile(
        self, *, expected: RestoredHold, decision: ReconciliationDecision
    ) -> ReconciliationReceipt:
        """Record one decision for the inspected registration and return its durable receipt."""
        if not _provided(decision):
            raise MaintenanceError(reason="authority")
        updated = await self._owner().change(
            expected=expected, binding=expected.binding, decision=decision
        )
        if updated.receipt is None:
            raise MaintenanceError(reason="integrity")
        return updated.receipt
