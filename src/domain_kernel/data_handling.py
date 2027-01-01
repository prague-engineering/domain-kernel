"""Detached data inventory and the host's current per-operation decisions."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from domain_kernel.configuration import InferenceDestination


class DataCategory(StrEnum):
    """Independently accounted copies, including durable derived material."""

    STATEMENT = "statement"
    ORIGINAL = "original"
    EXTRACTED_TEXT = "extracted_text"
    EVIDENCE_REFERENCE = "evidence_reference"
    EVIDENCE_EXCERPT = "evidence_excerpt"
    QUOTATION = "quotation"
    DEFINITION = "definition"
    REVIEW_DECISION = "review_decision"
    DISCOVERY_GUIDANCE = "discovery_guidance"
    MODEL_REQUEST = "model_request"
    MODEL_RESPONSE = "model_response"
    EXECUTION_RECORD = "execution_record"
    REFERENCE_DEFINITION = "reference_definition"
    ONTOLOGY = "ontology"
    PACK_DOCUMENTATION = "pack_documentation"
    NOTICE = "notice"
    LOG = "log"
    CACHE = "cache"
    EXPORT = "export"
    BACKUP = "backup"


class DataAction(StrEnum):
    """Independent rights. A grant cannot be reused for another operation."""

    PROCESS = "process"
    RETAIN = "retain"
    READ = "read"
    TRANSMIT = "transmit"
    REMOVE = "remove"


@dataclass(frozen=True, slots=True, kw_only=True)
class DataAccess:
    """Host authorization input. Body bytes are sensitive and for this decision only."""

    action: DataAction
    category: DataCategory
    actor: str
    destination: InferenceDestination | None = None
    content: bytes | None = field(default=None, repr=False)
    reference: str | None = field(default=None, repr=False)


class DataAuthority(Protocol):
    """A trusted host callback must return an explicit current grant."""

    def allows(self, *, access: DataAccess) -> bool:
        """Decide this access without persisting the supplied content.

        For discovery handoff or reader entry, return True only if this exact
        processing or transmission grant will hold through entry, including
        intervening SDK checks. Otherwise return False. Answer each recheck
        independently. A grant covers no other operation or retry and makes
        no promise about gateway capabilities or the reader descriptor.
        """
        ...


def granted(*, authority: DataAuthority | None, access: DataAccess) -> bool:
    """An installed authority must grant the operation explicitly and without error."""
    if authority is None:
        return True
    try:
        return authority.allows(access=access) is True
    except Exception:  # noqa: BLE001 - Host failures may contain credentials or request bodies.
        return False


@dataclass(frozen=True, slots=True, kw_only=True)
class RetentionRecord:
    """Describe possible new copies separately from transfer decisions."""

    category: DataCategory
    disposition: str
    locations: tuple[str, ...]
    explanation: str
    transmission: str = "separate_authorization"


@dataclass(frozen=True, slots=True, kw_only=True)
class InferenceReport:
    """A route description never constitutes permission to send."""

    gateway: str
    intended_routes: tuple[InferenceDestination, ...]
    permitted_destinations: tuple[InferenceDestination, ...]
    allow_loopback_http: bool
    offline: bool
    explanation: str


@dataclass(frozen=True, slots=True, kw_only=True)
class LocalProcessingReport:
    """Provisioning requirements, without probing or naming private files."""

    required_assets: tuple[str, ...]
    explanation: str
