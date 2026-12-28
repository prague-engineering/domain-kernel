"""Nonauthoritative response retained across interruption before admission."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from domain_kernel.discovery.domain.snapshots.discovery_draft import DiscoveryDraft
    from domain_kernel.discovery.domain.value_objects.admission_frame import AdmissionFrame
    from domain_kernel.shared.identifiers.content_hash import ContentHash


@dataclass(frozen=True, slots=True, kw_only=True)
class SealedDraft:
    """Retain the typed result and issuance, never the provider envelope."""

    draft: DiscoveryDraft
    frame: AdmissionFrame
    binding: ContentHash
