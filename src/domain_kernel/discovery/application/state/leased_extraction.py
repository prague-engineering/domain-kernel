"""Track the current lease for one captured extraction invocation."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from domain_kernel.discovery.domain.value_objects.issued_evidence import IssuedEvidence
    from domain_kernel.discovery.domain.value_objects.proposal_submission import ProposalSubmission
    from domain_kernel.shared.application.idempotency.invocation import Invocation
    from domain_kernel.shared.application.idempotency.lease import Lease

__all__ = ["_LeasedExtraction"]


@dataclass(kw_only=True)
class _LeasedExtraction:
    """Track the current lease for one captured extraction invocation."""

    invocation: Invocation
    lease: Lease
    issued: tuple[IssuedEvidence, ...] = ()
    submission: ProposalSubmission | None = None
