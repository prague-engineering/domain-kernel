"""Detached values crossing the operator, verifier and host boundaries."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Literal

from domain_kernel.shared.errors.domain_kernel_error import DomainKernelError

if TYPE_CHECKING:
    from domain_kernel.configuration import ClientConfiguration
    from domain_kernel.diagnostics import DatabaseInspection

_GUIDANCE = {
    "unsupported": "Select local SQLite and local filesystem stores with durable exclusive moves.",
    "source_changed": "Reinspect the unchanged source and confirm a new window.",
    "incompatible": "Use a compatible WS-1 build and its registered target.",
    "busy": "Stop other writers and finish external operations before inspecting again.",
    "window": "Confirm current host exclusion and quiescence for this inspection.",
    "integrity": "Preserve the files and obtain a complete verified copy and matching receipt.",
    "storage": "Check space and private storage access. Inspect the result before retrying.",
    "destination": "Select a separate unused destination under a stable local parent.",
    "verification": "Use a separate SDK process with the exact pending and backup receipts.",
    "stale": "Inspect the current hold, work registration and host authority again.",
    "retention": "Resolve the destination copy policy and required originals before continuing.",
    "authority": "Register current attributable work and account for later and unknown effects.",
}


class MaintenanceError(DomainKernelError):
    """A safe maintenance refusal. Read code and recovery_guidance before another action."""

    def __init__(self, *, reason: str) -> None:
        """Expose only recognized categories and fixed guidance."""
        self.recovery_guidance: str = _GUIDANCE.get(reason, _GUIDANCE["integrity"])
        super().__init__(
            message=self.recovery_guidance, code=reason if reason in _GUIDANCE else "integrity"
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class WorkspaceTarget:
    """The reader's supported catalog and versions, including optional restoration records."""

    generation: str
    schema_version: str
    families: tuple[tuple[str, int], ...]
    wire: str


@dataclass(frozen=True, slots=True, kw_only=True)
class MaintenanceWindow:
    """Confirm a specific inspection while the host still excludes writers and effects."""

    actor: str
    inspection: str
    exclusive: bool
    quiescent: bool


@dataclass(frozen=True, slots=True, kw_only=True, repr=False)
class Location:
    """Private volume and object binding. An absent store uses its existing ancestor."""

    path: str
    device: int
    inode: int
    absent: bool = False


@dataclass(frozen=True, slots=True, kw_only=True, repr=False)
class WorkspaceOrigin:
    """Keep these source coordinates private and separate from the backup."""

    database: Location
    stores: tuple[tuple[str, Location], ...]
    inventory: str
    identity: str


@dataclass(frozen=True, slots=True, kw_only=True)
class WorkBinding:
    """Host registration for one exact intended effect at one restored instance."""

    destination: str
    actor: str
    intent: str
    authority: str
    revision: int


@dataclass(frozen=True, slots=True, kw_only=True)
class ReconciliationDecision:
    """The host's independent disposition of later and potentially unobserved effects."""

    identity: str
    origin: str
    snapshot: str
    work: WorkBinding
    later: Literal["accounted", "spent", "unresolved"]
    unknown: Literal["excluded", "deduplicated", "unresolved"]


@dataclass(frozen=True, slots=True, kw_only=True)
class ReconciliationReceipt:
    """One historical host decision and its committed hold version."""

    decision: ReconciliationDecision
    version: int


@dataclass(frozen=True, slots=True, kw_only=True)
class RestoredHold:
    """Restored provenance and the current application of the latest decision."""

    origin: str
    snapshot: str
    destination: str
    version: int
    binding: WorkBinding | None
    receipt: ReconciliationReceipt | None
    reason: str
    applies: bool

    def eligible(  # noqa: PLR0913 - Each host gate must be checked independently.
        self,
        *,
        work: WorkBinding,
        boundary: Literal["managed", "custom"],
        operation: Literal["new", "retry", "continuation"],
        authorized: bool,
        policy_allows: bool,
        allowance_remaining: bool,
    ) -> bool:
        """Check a current inspection locally. Never reserve, replenish or authorize a send."""
        return (
            self.applies
            and self.binding == work
            and self.receipt is not None
            and self.receipt.version == self.version
            and self.receipt.decision.work == work
            and self.receipt.decision.origin == self.origin
            and self.receipt.decision.snapshot == self.snapshot
            and work.destination == self.destination
            and self.receipt.decision.later == "accounted"
            and self.receipt.decision.unknown in ("excluded", "deduplicated")
            and boundary in ("managed", "custom")
            and operation in ("new", "retry", "continuation")
            and authorized is True
            and policy_allows is True
            and allowance_remaining is True
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class WorkspaceInspection:
    """A detached selection, including the versioned hold for a restored instance."""

    database: DatabaseInspection
    origin: WorkspaceOrigin = field(repr=False)
    token: str
    hold: RestoredHold | None


@dataclass(frozen=True, slots=True, kw_only=True)
class BackupReceipt:
    """Keep independently in protected host storage to authenticate the exact manifest."""

    origin: WorkspaceOrigin = field(repr=False)
    snapshot: str
    manifest: str


@dataclass(frozen=True, slots=True, kw_only=True)
class PendingRestore:
    """Private handoff to a different process. No active workspace has been selected."""

    backup: Location = field(repr=False)
    parent: Location = field(repr=False)
    stage: Location = field(repr=False)
    destination: str = field(repr=False)
    instance: str
    creator: int
    receipt: BackupReceipt = field(repr=False)


@dataclass(frozen=True, slots=True, kw_only=True)
class VerifiedWorkspace:
    """A verified held copy available for explicit host selection."""

    config: ClientConfiguration = field(repr=False)
    hold: RestoredHold
