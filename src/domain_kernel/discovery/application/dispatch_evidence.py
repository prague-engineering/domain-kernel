"""Cross-check prepared discovery requests against the same workspace snapshot."""

from __future__ import annotations

from typing import TYPE_CHECKING, final

from domain_kernel.shared.application.protocols.pending_dispatches import PendingDispatches
from domain_kernel.shared.errors.stale_state_error import StaleStateError

if TYPE_CHECKING:
    from domain_kernel.discovery.application.protocols.discovery_transaction import (
        DiscoveryTransaction,
    )
    from domain_kernel.discovery.domain.snapshots.discovery_run import DiscoveryRun


@final
class DispatchEvidence:
    """Compare run and dispatch records within one consistent workspace read."""

    @classmethod
    async def require_complete(
        cls, *, transaction: DiscoveryTransaction, run: DiscoveryRun
    ) -> None:
        """Refuse an incomplete history before either explicit or same-key recovery."""
        if run.ledger is not None and (
            not run.ledger.complete or await cls.unmatched(transaction=transaction, run=run)
        ):
            raise StaleStateError(message="Restore the original discovery history.")

    @staticmethod
    async def unmatched(*, transaction: DiscoveryTransaction, run: DiscoveryRun) -> frozenset[str]:
        """A pending send must match the last reservation, even when a prior attempt survives."""
        if run.ledger is None:
            return frozenset()
        reservations = {
            request.id: request.reservation_ids
            for record in run.ledger.invocations
            for request in record.header.requests
        }
        unresolved = {
            req.id
            for row in run.ledger.invocations
            for req in row.header.requests
            if req.attempts and req.attempts[-1].uncertain
        }
        indexed = {
            slot.id: slot.reservation_ids for entry in run.ledger.index for slot in entry.requests
        }
        if not indexed or not isinstance(transaction.operations, PendingDispatches):
            return frozenset(indexed)
        pending = await transaction.operations.pending_attempts(
            scope=run.snapshot.scope, keys=frozenset(indexed)
        )
        return frozenset(
            key
            for key, chain in indexed.items()
            if reservations.get(key) != chain
            or (key in pending) != (key in unresolved)
            or (key in pending and chain[-1:] != (pending[key],))
        )
