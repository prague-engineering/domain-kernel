"""Discovery discovery run."""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from domain_kernel.discovery.domain.enums.run_status import RunStatus
from domain_kernel.discovery.domain.value_objects.discovery_outcome import DiscoveryOutcome
from domain_kernel.discovery.domain.value_objects.source_checkpoint import SourceCheckpoint
from domain_kernel.shared.hashing import Hashing
from domain_kernel.shared.validators.sequence_validation import SequenceValidation
from domain_kernel.shared.validators.text_validation import TextValidation

if TYPE_CHECKING:
    from domain_kernel.discovery.domain.snapshots.discovery_result import DiscoveryResult
    from domain_kernel.discovery.domain.value_objects.execution_decision import ExecutionDecision
    from domain_kernel.discovery.domain.value_objects.execution_ledger import ExecutionLedger
    from domain_kernel.discovery.domain.value_objects.proposal_admission import ProposalAdmission
    from domain_kernel.discovery.domain.value_objects.sealed_draft import SealedDraft


@dataclass(frozen=True, kw_only=True)
class DiscoveryRun:
    """The replayable request and all of its durable source checkpoints."""

    snapshot: DiscoveryResult
    actor: str
    schema_json: str
    tasks: tuple[SourceCheckpoint, ...]
    workflow_profile: str | None = None
    schema_version: str | None = None
    previous_outcomes: tuple[DiscoveryOutcome, ...] = ()
    sealed: SealedDraft | None = None
    admissions: tuple[ProposalAdmission, ...] = ()
    execution: tuple[ExecutionDecision, ...] = ()
    ledger: ExecutionLedger | None = None

    def __post_init__(self) -> None:
        """Require the captured schema bytes and detached exact source checkpoints."""
        TextValidation.require_text(value=self.actor, field="Run actor")
        TextValidation.require_text(value=self.schema_json, field="Response schema")
        if self.workflow_profile is not None:
            TextValidation.require_text(
                value=self.workflow_profile, field="Discovery workflow profile"
            )

        if self.schema_version is not None:
            TextValidation.require_text(value=self.schema_version, field="Discovery schema policy")

        if self.snapshot.prompt.response_schema_hash != Hashing.hash_bytes(
            content=self.schema_json.encode()
        ):
            raise ValueError("Use the exact response schema captured before discovery.")

        tasks = SequenceValidation.snapshot_sequence(
            items=self.tasks, item_type=SourceCheckpoint, field="Source checkpoints"
        )
        if (
            not tasks
            or len({(item.source, item.exact_identity) for item in tasks}) != len(tasks)
            or len({item.exact_processing is None for item in tasks}) != 1
            or any(item.source.project_id != self.snapshot.scope.project_id for item in tasks)
        ):
            raise ValueError(
                "Use distinct exact captures or distinct revisions scoped to this project."
            )

        if tasks[0].exact_processing is not None and (
            self.snapshot.experiment_from_id is not None or self.snapshot.parent_run_id is not None
        ):
            raise ValueError("An exact selection cannot have an experiment or continuation parent.")

        if self.ledger is not None and (
            len(self.ledger.processings) != len(tasks)
            or any(item.header.run_id != self.snapshot.id for item in self.ledger.invocations)
            or any(item.run_id != self.snapshot.id for item in self.ledger.index)
        ):
            raise ValueError("Keep the processing selection of every source in run order.")
        if (
            tasks[0].exact_processing is not None
            and self.ledger is not None
            and (self.ledger.processings != tuple((item.exact_processing,) for item in tasks))
        ):
            raise ValueError("Bind every exact checkpoint to its registered processing.")
        object.__setattr__(self, "tasks", tasks)

        history = SequenceValidation.snapshot_sequence(
            items=self.previous_outcomes, item_type=DiscoveryOutcome, field="Discovery outcomes"
        )
        versions = [item.version for item in history]
        if versions != sorted(set(versions)) or any(
            item.run_id != self.snapshot.id
            or item.version >= self.snapshot.version
            or item.sources != tuple(task.source for task in tasks)
            or item.instructions != self.snapshot.prompt.instructions_hash
            for item in history
        ):
            raise ValueError("Keep the ordered terminal outcomes for these exact inputs.")
        object.__setattr__(self, "previous_outcomes", history)

    @property
    def exact(self) -> bool:
        """Identify registrations that require processing-aware execution."""
        return self.tasks[0].exact_processing is not None

    @property
    def selected_processings(self) -> tuple[tuple[str, ...], ...] | None:
        """Use completed source captures without changing the registered run intent."""
        if self.ledger is None:
            return None
        return tuple(
            (task.completed_processing,) if task.completed_processing is not None else original
            for task, original in zip(self.tasks, self.ledger.processings, strict=True)
        )

    def outcome(self) -> DiscoveryOutcome | None:
        """Capture a completed attempt before any later resume replaces its failures."""
        state = self.snapshot
        if state.status in (RunStatus.INGESTING, RunStatus.EXTRACTING, RunStatus.RECONCILING):
            return None
        return DiscoveryOutcome(
            run_id=state.id,
            version=state.version,
            status=state.status,
            discovery_id=state.discovery_id,
            reconciliation_id=state.reconciliation_id,
            profile=self.workflow_profile,
            strategy=self.schema_version or state.prompt.response_schema_version,
            instructions=state.prompt.instructions_hash,
            sources=tuple(task.source for task in self.tasks),
            failures=tuple(state.failures),
        )

    def advance(
        self,
        *,
        status: RunStatus,
        task: SourceCheckpoint | None = None,
    ) -> DiscoveryRun:
        """Record a stage or advance exactly one source while preserving earlier work."""
        if self.exact:
            raise ValueError("Exact registrations require processing-aware execution.")
        tasks = self.tasks
        snapshot = self.snapshot
        draft_id = snapshot.discovery_id
        alignment_id = snapshot.reconciliation_id
        if task is not None:
            if all(item.source != task.source for item in tasks):
                raise ValueError("Advance a source captured by this discovery run.")

            tasks = tuple(task if item.source == task.source else item for item in tasks)
            if task.draft_id is not None and self.schema_version is None:
                draft_id, alignment_id = task.draft_id, task.alignment_id

        previous = self.outcome()
        return replace(
            self,
            previous_outcomes=self.previous_outcomes
            if previous is None
            else (*self.previous_outcomes, previous),
            tasks=tasks,
            snapshot=replace(
                snapshot,
                version=snapshot.version + 1,
                status=status,
                failures=tuple(item.failure for item in tasks if item.failure is not None),
                discovery_id=draft_id,
                reconciliation_id=alignment_id,
            ),
        )
