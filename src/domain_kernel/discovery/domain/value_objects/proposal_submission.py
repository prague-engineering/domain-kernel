"""Persist the original SDK-sealed response separately from its rebound draft."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from domain_kernel.discovery.domain.value_objects.evidence_receipt import EvidenceReceipt
    from domain_kernel.discovery.domain.value_objects.proposal_batch import ProposalBatch
    from domain_kernel.discovery.domain.value_objects.proposal_scope import ProposalScope
    from domain_kernel.shared.identifiers.content_hash import ContentHash
    from domain_kernel.sources.domain.models import Evidence


@dataclass(frozen=True, slots=True, kw_only=True)
class ProposalSubmission:
    """Only captured correspondence and committed citations survive reader revocation."""

    scope: ProposalScope
    receipt: EvidenceReceipt
    batch: ProposalBatch = field(repr=False)
    payload: bytes = field(repr=False)
    evidence: tuple[Evidence, ...] = field(repr=False)
    checked_shapes: tuple[ContentHash, ...]
