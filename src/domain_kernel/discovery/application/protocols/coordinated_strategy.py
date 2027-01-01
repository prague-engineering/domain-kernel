"""Internal boundary for a coordinated reader with no gateway dependency."""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from domain_kernel.discovery.application.services.reader_recorder import ReaderRecorder
    from domain_kernel.discovery.application.settings.extraction_settings import ExtractionSettings
    from domain_kernel.discovery.domain.value_objects.proposal_submission import ProposalSubmission


class CoordinatedStrategy(Protocol):
    """Run one SDK-owned custom invocation on a registered source selection."""

    async def execute(
        self, *, recorder: ReaderRecorder, settings: ExtractionSettings
    ) -> ProposalSubmission:
        """Execute against the current owner without dispatching a gateway request."""
        ...
