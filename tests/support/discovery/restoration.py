"""Controlled host disposition for the existing restore contract."""

from domain_kernel.maintenance.contracts import (
    ReconciliationDecision,
    ReconciliationReceipt,
    RestoredHold,
    WorkBinding,
)


def restored(*, actor: str, intent: str, policy: str) -> RestoredHold:
    """Identify the exact restored work and independently account for later effects."""
    binding = WorkBinding(
        destination="copy",
        actor=actor,
        intent=intent,
        authority=policy,
        revision=1,
    )
    decision = ReconciliationDecision(
        identity="reconcile-after-copy",
        origin="original",
        snapshot="backup",
        work=binding,
        later="accounted",
        unknown="deduplicated",
    )
    return RestoredHold(
        origin="original",
        snapshot="backup",
        destination="copy",
        version=2,
        binding=binding,
        receipt=ReconciliationReceipt(decision=decision, version=2),
        reason="controlled snapshot",
        applies=True,
    )
