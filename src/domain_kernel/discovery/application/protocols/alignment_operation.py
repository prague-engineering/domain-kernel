"""Discovery alignment operation."""

from __future__ import annotations

from abc import ABCMeta, abstractmethod
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from domain_kernel.discovery.application.state.worker import _Worker
    from domain_kernel.discovery.domain.identifiers.discovery_draft_id import DiscoveryDraftId
    from domain_kernel.reconciliation.domain.models import Alignment


class AlignmentOperation(Protocol, metaclass=ABCMeta):
    """Prepare the ordinary, independently callable reconciliation stage."""

    @abstractmethod
    async def __call__(
        self,
        *,
        owner: _Worker | None = None,
        actor: str,
        discovery_id: DiscoveryDraftId,
        idempotency_key: str,
    ) -> Alignment:
        """Return the durable preparation for this exact draft."""
        ...
