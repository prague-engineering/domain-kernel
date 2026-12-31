"""Capture the exact model, source selection, and retry intent for a new discovery run."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from domain_kernel.shared.validators.sequence_validation import SequenceValidation
from domain_kernel.sources.domain.models import IngestedSource

if TYPE_CHECKING:
    from collections.abc import Sequence

    from domain_kernel.discovery.domain.snapshots.discovery_result import DiscoveryResult
    from domain_kernel.discovery.domain.types.progress_callback import ProgressCallback
    from domain_kernel.discovery.domain.value_objects.interpretation_context import (
        InterpretationContext,
    )
    from domain_kernel.discovery.domain.value_objects.schema_discovery_options import (
        SchemaDiscoveryOptions,
    )
    from domain_kernel.sources.application.contracts import BatchIngestionResult
    from domain_kernel.sources.domain.models import SourceRevision


@dataclass(frozen=True, kw_only=True)
class StartDiscoveryCommand:
    """Capture the exact model, source selection, and retry intent for a new discovery run."""

    actor: str
    context: InterpretationContext
    sources: Sequence[SourceRevision]
    additional_instructions: str | None
    prompt_override: str | None
    idempotency_key: str | None
    on_progress: ProgressCallback | None
    schema_options: SchemaDiscoveryOptions | None = None
    experiment_from: DiscoveryResult | None = None
    exact: IngestedSource | Sequence[IngestedSource] | BatchIngestionResult | None = None
    captures: tuple[IngestedSource, ...] = field(init=False, default=(), repr=False)

    def __post_init__(self) -> None:
        """Detach explicit captures before the caller can change the selection."""
        if self.exact is None:
            return
        if self.sources or self.experiment_from is not None:
            raise ValueError("Supply only one discovery selector for exact registration.")
        # Keep the optional configuration stack out of package and domain imports.
        from domain_kernel.sources.application.contracts import (  # noqa: PLC0415
            BatchIngestionResult,
        )

        if isinstance(self.exact, BatchIngestionResult):
            if self.exact.failures:
                raise ValueError("Select successes explicitly from a batch with failed inputs.")
            items = tuple(item.ingested_source for item in self.exact.successes)
        elif isinstance(self.exact, IngestedSource):
            items = (self.exact,)
        else:
            items = SequenceValidation.snapshot_sequence(
                items=self.exact, item_type=IngestedSource, field="Exact captures"
            )
            object.__setattr__(self, "exact", items)
        if not items:
            raise ValueError("Supply a nonempty selection of inspected captures.")
        object.__setattr__(self, "captures", items)
