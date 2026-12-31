"""Canonical discovery request inputs shared by registration and recovery."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING, final

from domain_kernel.discovery.application.codecs.execution_framing import ExecutionFraming
from domain_kernel.discovery.application.errors.dispatch_denied_error import DispatchDeniedError
from domain_kernel.discovery.application.requests.extraction_request import ExtractionRequest
from domain_kernel.discovery.application.state.execution_clock import ExecutionClock
from domain_kernel.discovery.domain.value_objects.execution_budget import ExecutionBudget
from domain_kernel.discovery.domain.value_objects.execution_ledger import ExecutionLedger
from domain_kernel.discovery.domain.value_objects.source_checkpoint import SourceCheckpoint
from domain_kernel.shared.domain.codecs.record_codec import RecordCodec
from domain_kernel.shared.errors.missing_capability_error import MissingCapabilityError
from domain_kernel.shared.hashing import Hashing
from domain_kernel.sources.application.capture_access import CaptureRepository
from domain_kernel.sources.application.ports import CorpusRepository, SourceTransaction
from domain_kernel.sources.domain.coverage import CoverageStatus

if TYPE_CHECKING:
    from domain_kernel.discovery.application.protocols.discovery_transaction import (
        DiscoveryTransaction,
    )
    from domain_kernel.discovery.application.value_objects.execution_key import ExecutionKey
    from domain_kernel.discovery.domain.identifiers.discovery_draft_id import DiscoveryDraftId
    from domain_kernel.discovery.domain.identifiers.discovery_run_id import DiscoveryRunId
    from domain_kernel.discovery.domain.snapshots.discovery_run import DiscoveryRun
    from domain_kernel.discovery.domain.snapshots.extraction_intent import ExtractionIntent
    from domain_kernel.discovery.domain.value_objects.discovery_prompt import DiscoveryPrompt
    from domain_kernel.discovery.domain.value_objects.execution_profile import ExecutionProfile
    from domain_kernel.shared.json_value import JsonValue
    from domain_kernel.sources.domain.models import Evidence, IngestedSource, SourceRevision


@final
class DiscoveryIntent:
    """Reconstruct the request used for both discovery registration and replay."""

    @staticmethod
    def source_key(*, run_id: DiscoveryRunId, source: SourceRevision) -> str:
        """Identify the per-source extraction independently of consolidation or retries."""
        return Hashing.hash_json(value=RecordCodec.to_value(value=(run_id, source))).value

    @staticmethod
    def consolidation_key(
        *,
        schema_version: str | None,
        run_id: DiscoveryRunId,
        sources: tuple[DiscoveryDraftId, ...],
        prior: DiscoveryDraftId | None,
    ) -> str:
        """Distinguish consolidation of the ordered source drafts from a repair of prior work."""
        return Hashing.hash_json(
            value=RecordCodec.to_value(
                value=(schema_version, run_id, sources, *((prior,) if prior is not None else ()))
            )
        ).value

    @staticmethod
    def extraction(
        *,
        revisions: tuple[SourceRevision, ...],
        prompt: DiscoveryPrompt,
        schema_version: str | None,
        sources: tuple[DiscoveryDraftId, ...] | None,
    ) -> JsonValue:
        """Reproduce the exact standalone, source or consolidated extraction request."""
        return RecordCodec.to_value(
            value=(
                revisions,
                prompt.additional_instructions,
                prompt.prompt_override,
                *((schema_version,) if schema_version is not None else ()),
                *((sources,) if sources is not None else ()),
            )
        )

    @staticmethod
    def fingerprint(
        *, request: ExtractionRequest | ExtractionIntent, corpus: tuple[Evidence, ...]
    ) -> str:
        """Recover standalone processing or include the workflow's additional inputs."""
        inputs: tuple[object, ...] = (request.prompt, request.context, corpus)
        if isinstance(request, ExtractionRequest):
            if request.ancestry:
                inputs += (tuple(draft.id for draft in request.ancestry),)
            if request.schema_version is not None:
                inputs += (request.schema_version,)
            if request.schema_sources is not None:
                inputs += (tuple(draft.id for draft in request.schema_sources),)
        return Hashing.hash_json(value=RecordCodec.to_value(value=inputs)).value

    @staticmethod
    def current(
        *, revisions: tuple[SourceRevision, ...], prompt: DiscoveryPrompt
    ) -> tuple[JsonValue, ...]:
        """Recover the ordered sources and caller inputs without regenerating the prompt."""
        return (
            RecordCodec.to_value(value=revisions),
            prompt.additional_instructions,
            prompt.prompt_override,
            RecordCodec.to_value(value=prompt.schema_options),
        )

    @staticmethod
    def v23_requested(*, intent: tuple[JsonValue, ...], coverage: str) -> JsonValue:
        """Reconstruct only the old v23 wire identity, never its retired selectors."""
        revisions, instructions, override, options = intent
        if not isinstance(options, dict) or not isinstance(fields := options.get("fields"), dict):
            raise TypeError("Encode the captured discovery options as a record.")

        return (
            revisions,
            instructions,
            override,
            {
                **options,
                "fields": {
                    **fields,
                    "workflow_version": "v23",
                    "coverage_strategy": coverage,
                    "reference_guidance": "late_mapping",
                },
            },
        )

    @staticmethod
    def fields(
        *, run: DiscoveryRun, policy: str, processings: tuple[tuple[str, ...], ...]
    ) -> JsonValue:
        """Pin the exact ordered job independently of attempts, clocks and run IDs."""
        state = run.snapshot
        link = (
            ("continuation", state.parent_run_id.value)
            if state.parent_run_id is not None
            else ("experiment", state.experiment_from_id.value)
            if state.experiment_from_id is not None
            else None
        )
        return (
            state.scope.project_id.value,
            state.scope.model_id.value,
            # Alignment advances the workspace counter without approving anything.
            # Bind every approved revision and pin, independently of pending cases.
            RecordCodec.to_value(
                value=(
                    state.context.model_description,
                    tuple(state.context.approved_definitions),
                    state.context.reference_pack,
                    state.context.baseline,
                    state.context.dependencies,
                )
            ),
            tuple(
                (RecordCodec.to_value(value=task.source), processing)
                for task, processing in zip(run.tasks, processings, strict=True)
            ),
            RecordCodec.to_value(value=state.prompt),
            run.schema_version,
            run.workflow_profile,
            policy,
            (
                "exact",
                RecordCodec.to_value(
                    value=tuple((task.exact_identity, task.exact_coverage) for task in run.tasks)
                ),
            )
            if run.exact
            else link,
        )

    @staticmethod
    async def verify_captures(
        *,
        transaction: DiscoveryTransaction,
        captures: tuple[IngestedSource, ...],
    ) -> tuple[SourceCheckpoint, ...]:
        """Verify every inspected receipt under the registration writer before claiming work."""
        if not isinstance(transaction, SourceTransaction) or not isinstance(
            transaction.sources, CaptureRepository
        ):
            raise MissingCapabilityError(message="Configure exact capture access.")
        verified: list[SourceCheckpoint] = []
        for inspected in captures:
            pin = await transaction.sources.pin_capture(inspected=inspected)
            if (
                pin.revision != inspected.revision
                or pin.fingerprint != inspected.processing_fingerprint
            ):
                raise ValueError("Verify the precise registered capture.")
            verified.append(
                SourceCheckpoint(
                    source=pin.revision,
                    exact_processing=pin.fingerprint,
                    exact_identity=pin.identity,
                    exact_coverage=pin.coverage,
                )
            )
        return tuple(verified)

    @staticmethod
    async def capture(
        *,
        run: DiscoveryRun,
        transaction: DiscoveryTransaction,
        key: ExecutionKey,
        policy: ExecutionProfile,
        processings: tuple[tuple[str, ...], ...] | None,
    ) -> DiscoveryRun:
        """Select current processing identities under the registration writer."""
        if processings is not None:
            selections = processings
        elif run.exact:
            selections = tuple(
                (task.exact_processing,) for task in run.tasks if task.exact_processing is not None
            )
        else:
            if not isinstance(transaction, SourceTransaction) or not isinstance(
                transaction.sources, CorpusRepository
            ):
                raise MissingCapabilityError(message="Configure source citation inventory access.")
            inventory: list[tuple[str, ...]] = []
            for task in run.tasks:
                cited = await transaction.sources.citations(revision=task.source)
                selected = tuple(dict.fromkeys(item.processing.fingerprint for item in cited))
                if not selected:
                    profile = await transaction.sources.profile(revision=task.source)
                    if profile is not None:
                        selected = (profile.processing.fingerprint,)
                inventory.append(selected)
            selections = tuple(inventory)
        fields = DiscoveryIntent.fields(run=run, policy=policy.identity, processings=selections)
        now = ExecutionClock.utc_now()
        if now is None or policy.limits is None:
            raise DispatchDeniedError(
                message="Restore trusted UTC and the execution policy before registration."
            )
        return replace(
            run,
            ledger=ExecutionLedger(
                budget=ExecutionBudget.start(limits=policy.limits, now=now),
                index=(),
                intent=key.fingerprint("intent", fields),
                profile=policy,
                key_version=key.version,
                processings=selections,
            ),
        )

    @staticmethod
    async def completed_capture(
        *, transaction: SourceTransaction, task: SourceCheckpoint, original: tuple[str, ...]
    ) -> SourceCheckpoint:
        """Accept only a finished capture of the exact deferred parser configuration."""
        if len(original) != 1:
            return task
        prior = await transaction.sources.profile(
            revision=task.source, processing_fingerprint=original[0]
        )
        if prior is None or not any(
            unit.status is CoverageStatus.DEFERRED for unit in prior.coverage
        ):
            return task
        current = await transaction.sources.profile(revision=task.source)
        if current is None or any(
            unit.status is CoverageStatus.DEFERRED for unit in current.coverage
        ):
            return task
        candidate = current.processing
        before = prior.processing
        if before.parser_options is None:
            # Empty captures lack the descriptor but commit to the full configuration.
            from domain_kernel.sources.application.file_parsing import FileParsing  # noqa: PLC0415

            empty = FileParsing(
                pages=prior.page_count,
                sections=(),
                tables=(),
                texts=(),
                coverage=tuple(prior.coverage),
            )
            if (
                empty.capture_fingerprint(configuration_fingerprint=candidate.fingerprint)
                != original[0]
            ):
                return task
        elif replace(before, fingerprint=candidate.fingerprint) != candidate:
            return task
        return replace(task, completed_processing=candidate.fingerprint)

    @staticmethod
    def binding(*, run: DiscoveryRun) -> JsonValue:
        """Verify the complete private scope even on a gateway-free historical read."""
        ledger = run.ledger
        if ledger is None:
            raise ValueError("Restore the original discovery receipt header.")
        fields = DiscoveryIntent.fields(
            run=run, policy=ledger.profile.identity, processings=ledger.processings
        )
        return (
            "DKEX1",
            ledger.intent,
            ledger.key_version,
            ledger.profile.delivery,
            ledger.profile.input_bytes,
            Hashing.hash_bytes(content=ExecutionFraming.encode(value=fields)).value,
        )
