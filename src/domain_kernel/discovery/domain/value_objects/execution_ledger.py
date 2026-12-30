"""Durable discovery execution records nested in the run checkpoint."""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from domain_kernel.discovery.domain.value_objects.invocation_index import InvocationIndex

if TYPE_CHECKING:
    from domain_kernel.discovery.domain.value_objects.execution_budget import ExecutionBudget
    from domain_kernel.discovery.domain.value_objects.execution_profile import ExecutionProfile
    from domain_kernel.discovery.domain.value_objects.invocation_record import InvocationRecord
    from domain_kernel.discovery.domain.value_objects.recovery_receipt import RecoveryReceipt


_DIGEST_LENGTH = len("hmac-sha256:") + 64


@dataclass(frozen=True, slots=True, kw_only=True)
class ExecutionLedger:
    """Pin one execution policy and one ordered processing inventory per source."""

    intent: str
    key_version: str
    profile: ExecutionProfile
    processings: tuple[tuple[str, ...], ...]
    index: tuple[InvocationIndex, ...]
    invocations: tuple[InvocationRecord, ...] = ()

    budget: ExecutionBudget | None = None
    decisions: tuple[RecoveryReceipt, ...] = ()

    def decision(self, *, previous: str) -> RecoveryReceipt | None:
        """Only the last disposition of this exact attempt can authorize a repeat."""
        return next(
            (d for d in reversed(self.decisions) if d.plan.previous_attempt_id == previous), None
        )

    def consume(self, receipt: RecoveryReceipt) -> ExecutionLedger:
        """Consume exactly the selected current decision inside a fenced checkpoint."""
        if self.decision(previous=receipt.plan.previous_attempt_id) != receipt:
            raise ValueError("Restore the exact recorded host decision.")
        return replace(
            self,
            decisions=tuple(
                replace(item, consumed=True) if item == receipt else item for item in self.decisions
            ),
        )

    @property
    def spent(self) -> int:
        """Charge reservations even when the last handoff was refused."""
        return sum(len(slot.reservation_ids) for owner in self.index for slot in owner.requests)

    @property
    def complete(self) -> bool:
        """Require affirmative evidence of each entry before advancing a checkpoint."""
        return self.index == tuple(
            InvocationIndex.capture(reader=item.header) for item in self.invocations
        ) and all(req.complete_history for item in self.invocations for req in item.header.requests)

    def checkpoint(self, *, invocations: tuple[InvocationRecord, ...]) -> ExecutionLedger:
        """Only the fenced writer advances the index. Restoration never rebuilds it."""
        if not self.complete:
            raise ValueError("Restore all recorded requests before advancing discovery.")
        return replace(
            self,
            invocations=invocations,
            index=tuple(InvocationIndex.capture(reader=item.header) for item in invocations),
        )

    def __post_init__(self) -> None:
        """Require protected, versioned identities and an explicit inventory."""
        if (
            not self.key_version
            or not self.processings
            or any(
                not digest.startswith("hmac-sha256:") or len(digest) != _DIGEST_LENGTH
                for digest in (self.intent, self.profile.identity, self.profile.delivery)
            )
        ):
            raise ValueError("Restore the complete discovery execution header.")
        owners = {item.id: item for item in self.index}
        requests = [slot for item in self.index for slot in item.requests]
        attempts = [key for slot in requests for key in slot.reservation_ids]
        if (
            len(owners) != len(self.index)
            or len({slot.id for slot in requests}) != len(requests)
            or len(set(attempts)) != len(attempts)
        ):
            raise ValueError("Keep separate invocation, request and reservation identities.")
        preceding = None
        keys: set[str] = set()
        remaining = iter(self.invocations)
        record = next(remaining, None)
        for entry in self.index:
            if record is not None and record.header.id == entry.id:
                if record.key in keys or record.header.predecessor_id != preceding:
                    raise ValueError("Keep the original invocation lineage.")
                keys.add(record.key)
                entry.check(reader=record.header)
                owned = {key for slot in entry.requests for key in slot.reservation_ids}
                if any(capture.attempt_id not in owned for capture in record.captures) or any(
                    req.policy != record.header.policy for req in record.header.requests
                ):
                    raise ValueError("Restore the authorized attempt and capture correspondence.")
                record = next(remaining, None)
            preceding = entry.id
        if record is not None:
            raise ValueError("Keep each invocation in its original position.")
