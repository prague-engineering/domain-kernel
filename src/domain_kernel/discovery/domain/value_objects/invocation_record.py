"""Keep execution authority and private journal locators out of the public view."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from domain_kernel.discovery.domain.value_objects.capture_reference import CaptureReference
    from domain_kernel.discovery.domain.value_objects.issued_evidence import IssuedEvidence
    from domain_kernel.discovery.domain.value_objects.reader_invocation import ReaderInvocation


@dataclass(frozen=True, slots=True, kw_only=True)
class InvocationRecord:
    """Keep execution authority and private journal locators out of the public view."""

    key: str
    header: ReaderInvocation
    issued: tuple[IssuedEvidence, ...]
    captures: tuple[CaptureReference, ...] = ()
    result: str | None = None
