"""Durable discovery execution records nested in the run checkpoint."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from domain_kernel.discovery.domain.value_objects.execution_profile import ExecutionProfile
    from domain_kernel.discovery.domain.value_objects.invocation_record import InvocationRecord


_DIGEST_LENGTH = len("hmac-sha256:") + 64


@dataclass(frozen=True, slots=True, kw_only=True)
class ExecutionLedger:
    """Pin one execution policy and one ordered processing inventory per source."""

    intent: str
    key_version: str
    profile: ExecutionProfile
    processings: tuple[tuple[str, ...], ...]
    invocations: tuple[InvocationRecord, ...] = ()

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
        preceding = None
        keys: set[str] = set()
        attempts: set[str] = set()
        for item in self.invocations:
            if item.key in keys or item.header.predecessor_id != preceding:
                raise ValueError("Keep the original invocation lineage.")
            keys.add(item.key)
            preceding = item.header.id
            owned = [key for req in item.header.requests for key in req.reservation_ids]
            if (
                len(owned) != len(set(owned))
                or attempts.intersection(owned)
                or any(capture.attempt_id not in owned for capture in item.captures)
                or any(req.policy != item.header.policy for req in item.header.requests)
            ):
                raise ValueError("Restore the authorized attempt and capture correspondence.")
            attempts.update(owned)
        if len({item.header.id for item in self.invocations}) != len(self.invocations):
            raise ValueError("Keep a separate namespace for each invocation.")
