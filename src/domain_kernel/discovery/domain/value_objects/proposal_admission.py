"""Complete identity reservation and sealed input for an admitted draft."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from domain_kernel.discovery.domain.value_objects.admission_frame import AdmissionFrame
    from domain_kernel.discovery.domain.value_objects.proposal_identity import ProposalIdentity
    from domain_kernel.shared.diagnostics.issue import Issue
    from domain_kernel.shared.domain.value_objects.definition_support import ProposedSupport
    from domain_kernel.shared.identifiers.content_hash import ContentHash


@dataclass(frozen=True, slots=True, kw_only=True)
class ProposalAdmission:
    """Only the coordinated writer can append this complete record to the owning run."""

    frame: AdmissionFrame
    identity: ProposalIdentity
    batch_digest: ContentHash
    support: tuple[ProposedSupport, ...]
    binding: ContentHash
    unsupported: tuple[Issue, ...] = ()
