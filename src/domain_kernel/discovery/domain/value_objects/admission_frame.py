"""Bind a captured result to the original coordinated request and issuance."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from domain_kernel.discovery.domain.identifiers.discovery_draft_id import DiscoveryDraftId
    from domain_kernel.discovery.domain.identifiers.discovery_run_id import DiscoveryRunId
    from domain_kernel.discovery.domain.identifiers.strategy_invocation_id import (
        StrategyInvocationId,
    )
    from domain_kernel.discovery.domain.value_objects.issued_evidence import IssuedEvidence
    from domain_kernel.discovery.domain.value_objects.proposal_submission import ProposalSubmission
    from domain_kernel.shared.identifiers.content_hash import ContentHash


@dataclass(frozen=True, slots=True, kw_only=True)
class AdmissionFrame:
    """Immutable original commitments, independent of any worker token."""

    run_id: DiscoveryRunId
    invocation_id: StrategyInvocationId
    draft_id: DiscoveryDraftId
    prior: DiscoveryDraftId | None
    key: str
    intent: ContentHash
    policy: ContentHash
    issued: tuple[IssuedEvidence, ...]
    receipt: ContentHash
    result: ContentHash
    submission: ProposalSubmission | None = None
