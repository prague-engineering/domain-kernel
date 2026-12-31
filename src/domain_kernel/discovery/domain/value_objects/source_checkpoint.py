"""Discovery source checkpoint."""

from __future__ import annotations

from dataclasses import dataclass, field

from domain_kernel.discovery.domain.identifiers.discovery_draft_id import DiscoveryDraftId
from domain_kernel.discovery.domain.value_objects.discovery_failure import DiscoveryFailure
from domain_kernel.reconciliation.domain.identifiers.alignment_id import AlignmentId
from domain_kernel.shared.identifiers.content_hash import ContentHash
from domain_kernel.shared.validators.runtime_type_validation import RuntimeTypeValidation
from domain_kernel.shared.validators.sequence_validation import SequenceValidation
from domain_kernel.shared.validators.text_validation import TextValidation
from domain_kernel.sources.domain.coverage import CoverageUnit
from domain_kernel.sources.domain.models import SourceRevision


@dataclass(frozen=True, kw_only=True)
class SourceCheckpoint:
    """Progress on one immutable input, retained independently of the worker."""

    source: SourceRevision
    draft_id: DiscoveryDraftId | None = None
    alignment_id: AlignmentId | None = None
    failure: DiscoveryFailure | None = None
    exact_processing: str | None = field(default=None, metadata={"omit_none": True})
    exact_identity: ContentHash | None = field(default=None, metadata={"omit_none": True})
    exact_coverage: tuple[CoverageUnit, ...] | None = field(
        default=None, metadata={"omit_none": True}
    )
    completed_processing: str | None = field(default=None, metadata={"omit_none": True})

    def __post_init__(self) -> None:
        """Keep each checkpoint attached to its exact source and ordered effects."""
        RuntimeTypeValidation.require_exact(
            value=self.source, expected=SourceRevision, field="Checkpoint source"
        )
        if self.exact_processing is None:
            if self.exact_identity is not None or self.exact_coverage is not None:
                raise ValueError("Keep capture identity and coverage with exact processing.")
        else:
            RuntimeTypeValidation.require_exact(
                value=self.exact_identity, expected=ContentHash, field="Capture identity"
            )
            if self.exact_coverage is not None:
                object.__setattr__(
                    self,
                    "exact_coverage",
                    SequenceValidation.snapshot_sequence(
                        items=self.exact_coverage, item_type=CoverageUnit, field="Capture coverage"
                    ),
                )
            TextValidation.require_text(value=self.exact_processing, field="Exact processing")
            if self.completed_processing is not None:
                raise ValueError("Keep the registered processing of an exact checkpoint.")
        if self.draft_id is not None:
            RuntimeTypeValidation.require_exact(
                value=self.draft_id, expected=DiscoveryDraftId, field="Draft ID"
            )

        if self.alignment_id is not None:
            RuntimeTypeValidation.require_exact(
                value=self.alignment_id, expected=AlignmentId, field="Alignment ID"
            )
            if self.draft_id is None or self.failure is not None:
                raise ValueError("Finish the exact draft before completing its alignment.")

        if self.failure is not None:
            RuntimeTypeValidation.require_exact(
                value=self.failure, expected=DiscoveryFailure, field="Checkpoint failure"
            )
            if self.failure.source != self.source:
                raise ValueError("Record failure against this exact source revision.")
