"""Restricted evidence access for a single authorized strategy invocation."""

from __future__ import annotations

from typing import TYPE_CHECKING, final

if TYPE_CHECKING:
    from domain_kernel.discovery.application.services.read_evidence_service import (
        ReadEvidenceService,
    )
    from domain_kernel.discovery.domain.identifiers.evidence_capture_id import EvidenceCaptureId
    from domain_kernel.discovery.domain.identifiers.evidence_cursor import EvidenceCursor
    from domain_kernel.discovery.domain.value_objects.evidence_page import EvidencePage
    from domain_kernel.discovery.domain.value_objects.evidence_read_limits import EvidenceReadLimits


@final
class EvidenceReader:
    """SDK-issued handle. Access ends when the owning strategy invocation ends."""

    def __init__(self, *, service: ReadEvidenceService) -> None:
        """Bind the SDK's invocation-owned read operation."""
        self._service = service

    @property
    def limits(self) -> EvidenceReadLimits:
        """Return the signed invocation limits without performing a read."""
        return self._service.manifest.limits

    async def page(
        self,
        *,
        cursor: EvidenceCursor | None = None,
        capture_id: EvidenceCaptureId | None = None,
        byte_limit: int,
    ) -> EvidencePage:
        """Read complete ordered entries from at most one capture.

        Start with no cursor. Continue with the same filter and byte limit while
        the status is MORE. Replays consume the read and evidence byte budgets.
        An INCOMPLETE terminal page preserves a limitation in the selected scope.

        Raises:
            EvidenceReadError: The request exceeds authority, availability or limits.
        """
        return await self._service.page(cursor=cursor, capture_id=capture_id, byte_limit=byte_limit)
