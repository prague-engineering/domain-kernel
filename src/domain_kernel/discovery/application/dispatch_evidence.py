"""Cross-check prepared discovery requests against the same workspace snapshot."""

from __future__ import annotations

from typing import TYPE_CHECKING, final

from domain_kernel.shared.application.protocols.pending_dispatches import PendingDispatches

if TYPE_CHECKING:
    from domain_kernel.discovery.application.protocols.discovery_transaction import (
        DiscoveryTransaction,
    )
    from domain_kernel.discovery.domain.snapshots.discovery_run import DiscoveryRun


@final
class DispatchEvidence:
    """Compare run and dispatch records within one consistent workspace read."""

    @staticmethod
    async def unmatched(*, transaction: DiscoveryTransaction, run: DiscoveryRun) -> frozenset[str]:
        """A pending send must match the last reservation, even when a prior attempt survives."""
        if run.ledger is None:
            return frozenset()
        last = {
            request.id: request.reservation_ids[-1] if request.reservation_ids else None
            for record in run.ledger.invocations
            for request in record.header.requests
        }
        if not last or not isinstance(transaction.operations, PendingDispatches):
            return frozenset(last)
        pending = await transaction.operations.pending_attempts(
            scope=run.snapshot.scope, keys=frozenset(last)
        )
        return frozenset(key for key, attempt in pending.items() if last[key] != attempt)
