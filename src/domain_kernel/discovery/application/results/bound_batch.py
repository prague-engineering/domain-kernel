"""Bind validated, detached #86 symbols to one durable identity inventory."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from domain_kernel.discovery.domain.value_objects.proposal_batch import ProposalBatch
    from domain_kernel.discovery.domain.value_objects.proposal_identity import ProposalIdentity
    from domain_kernel.shared.diagnostics.issue import Issue
    from domain_kernel.shared.domain.value_objects.definition_support import (
        ProposedSupport,
    )


@dataclass(frozen=True, slots=True, kw_only=True)
class BoundBatch:
    """A closed proposal group, still without decision or publication authority."""

    identity: ProposalIdentity
    batch: ProposalBatch
    support: tuple[ProposedSupport, ...]
    unsupported: tuple[Issue, ...] = ()
