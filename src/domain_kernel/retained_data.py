"""Detached references to managed copies. No payload, filename or credential is returned."""

from dataclasses import dataclass
from enum import StrEnum

from domain_kernel.data_handling import DataCategory
from domain_kernel.projects.domain.identifiers.project_id import ProjectId
from domain_kernel.sources.domain.identifiers.source_id import SourceId
from domain_kernel.sources.domain.identifiers.source_revision_id import SourceRevisionId


class RemovalCapability(StrEnum):
    """Distinguish supported payloads from shared and structural records."""

    REMOVABLE = "removable"
    SHARED = "shared"
    STRUCTURAL = "structural"


@dataclass(frozen=True, slots=True, kw_only=True)
class PayloadReference:
    """A versioned, project-scoped identity. Revalidated at every use."""

    project_id: ProjectId
    source_id: SourceId
    revision_id: SourceRevisionId
    category: DataCategory
    location: str
    key: str
    version: str


@dataclass(frozen=True, slots=True, kw_only=True)
class RetainedItem:
    """One current copy or immutable structural record."""

    reference: PayloadReference
    removal_capability: RemovalCapability
    explanation: str

    @property
    def category(self) -> DataCategory:
        """Return the copy's independent data class."""
        return self.reference.category

    @property
    def location(self) -> str:
        """Return a logical location without exposing a filesystem path."""
        return self.reference.location


@dataclass(frozen=True, slots=True, kw_only=True)
class RetainedData:
    """The selected workspace scope and its managed copies."""

    items: tuple[RetainedItem, ...]
    limitations: tuple[str, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class RemovalPlan:
    """Checked effects, requiring an independent current grant at removal."""

    targets: tuple[PayloadReference, ...]
    consequences: tuple[str, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class RemovalResult:
    """The exact receipt and outcome of a current availability check."""

    id: str
    verified: bool
    unavailable: tuple[PayloadReference, ...]
    limitations: tuple[str, ...]
