"""Exact invocation-local keys and their durable definition and child identities."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from domain_kernel.discovery.domain.identifiers.strategy_invocation_id import (
        StrategyInvocationId,
    )
    from domain_kernel.discovery.domain.value_objects.proposal_member import ProposalMember
    from domain_kernel.modeling.domain.identifiers.definition_id import DefinitionId


@dataclass(frozen=True, slots=True, kw_only=True)
class ProposalIdentity:
    """Reserve generated identities once and retain natural keys under each new owner."""

    invocation_id: StrategyInvocationId
    definitions: tuple[tuple[str, DefinitionId], ...]
    members: tuple[tuple[ProposalMember, str], ...]
