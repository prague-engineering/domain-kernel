"""Extract typed proposals with a captured prompt, exact evidence and guarded replay."""

from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager, suppress
from dataclasses import replace
from functools import partial
from typing import TYPE_CHECKING, final, override
from uuid import uuid4

from pydantic import TypeAdapter

from domain_kernel.discovery.application.codecs.structured_output import StructuredOutput
from domain_kernel.discovery.application.commands.extract_captured_proposals_command import (
    ExtractCapturedProposalsCommand,
)
from domain_kernel.discovery.application.discovery_intent import DiscoveryIntent
from domain_kernel.discovery.application.errors.dispatch_denied_error import DispatchDeniedError
from domain_kernel.discovery.application.errors.dispatch_uncertain_error import (
    DispatchUncertainError,
)
from domain_kernel.discovery.application.errors.inference_error import InferenceError
from domain_kernel.discovery.application.errors.inference_timeout_error import InferenceTimeoutError
from domain_kernel.discovery.application.errors.replay_unavailable_error import (
    ReplayUnavailableError,
)
from domain_kernel.discovery.application.factories.prompts import Prompts
from domain_kernel.discovery.application.guidance_access import GuidanceAccess
from domain_kernel.discovery.application.policies.attempt_policy import AttemptPolicy
from domain_kernel.discovery.application.policies.coordinated_batch_policy import (
    CoordinatedBatchPolicy,
)
from domain_kernel.discovery.application.policies.coverage import (
    continuation_policy as continuation,
)
from domain_kernel.discovery.application.policies.coverage import (
    omission_windows_policy as omission_windows,
)
from domain_kernel.discovery.application.policies.dispatch_policy import DispatchPolicy
from domain_kernel.discovery.application.protocols.batched_proposal_gateway import (
    BatchedProposalGateway,
)
from domain_kernel.discovery.application.protocols.binding_contract_gateway import (
    BindingContractGateway,
)
from domain_kernel.discovery.application.protocols.discovery_stage_limits import (
    DiscoveryStageLimits,
)
from domain_kernel.discovery.application.protocols.extract_proposals import ExtractProposals
from domain_kernel.discovery.application.protocols.profiled_discovery_gateway import (
    ProfiledDiscoveryGateway,
)
from domain_kernel.discovery.application.protocols.schema_discovery_gateway import (
    SchemaDiscoveryGateway,
)
from domain_kernel.discovery.application.requests.bound_proposal_input import (
    BoundProposalInput,
)
from domain_kernel.discovery.application.requests.extraction_request import ExtractionRequest
from domain_kernel.discovery.application.requests.inference_input import InferenceInput
from domain_kernel.discovery.application.requests.model_request import ModelRequest
from domain_kernel.discovery.application.results.model_response import ModelResponse
from domain_kernel.discovery.application.services.admission_service import AdmissionService
from domain_kernel.discovery.application.services.execution_writer import ExecutionWriter
from domain_kernel.discovery.application.services.reader_recorder import ReaderRecorder
from domain_kernel.discovery.application.services.submission_service import SubmissionService
from domain_kernel.discovery.application.state.leased_extraction import _LeasedExtraction
from domain_kernel.discovery.application.workflows import schema_mapping
from domain_kernel.discovery.application.workflows.compact_discovery import CompactDiscovery
from domain_kernel.discovery.domain.enums.run_status import RunStatus
from domain_kernel.discovery.domain.identifiers.discovery_draft_id import DiscoveryDraftId
from domain_kernel.discovery.domain.identifiers.discovery_run_id import DiscoveryRunId
from domain_kernel.discovery.domain.policies.schema_discovery_policy import SchemaDiscoveryPolicy
from domain_kernel.discovery.domain.snapshots.discovery_draft import DiscoveryDraft
from domain_kernel.discovery.domain.snapshots.extraction_intent import ExtractionIntent
from domain_kernel.discovery.domain.value_objects.discovery_progress import DiscoveryProgress
from domain_kernel.discovery.domain.value_objects.execution_profile import ExecutionProfile
from domain_kernel.discovery.domain.value_objects.extraction_provenance import ExtractionProvenance
from domain_kernel.discovery.domain.value_objects.proposal_submission import ProposalSubmission
from domain_kernel.limits import LimitConstraint, LimitReport
from domain_kernel.reference_packs.application.selection_ports import PackSelectionTransaction
from domain_kernel.shared.application.idempotency.invocation import Invocation
from domain_kernel.shared.application.idempotency.lease_renewal import LeaseRenewal
from domain_kernel.shared.application.idempotency.operation_outcome import OperationOutcome
from domain_kernel.shared.canonical_json import CanonicalJson
from domain_kernel.shared.domain.codecs.record_codec import RecordCodec
from domain_kernel.shared.errors.missing_capability_error import MissingCapabilityError
from domain_kernel.shared.errors.resource_limit_error import ResourceLimitError
from domain_kernel.shared.errors.scope_mismatch_error import ScopeMismatchError
from domain_kernel.shared.errors.stale_state_error import StaleStateError
from domain_kernel.shared.hashing import Hashing
from domain_kernel.shared.validators.runtime_type_validation import RuntimeTypeValidation
from domain_kernel.shared.validators.sequence_validation import SequenceValidation
from domain_kernel.shared.validators.text_validation import TextValidation
from domain_kernel.sources.domain.errors.evidence_unavailable_error import EvidenceUnavailableError
from domain_kernel.sources.domain.models import SourceRevision
from domain_kernel.sources.domain.parsed import ParsedTable

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Sequence

    from domain_kernel.discovery.application.commands.extract_proposals_command import (
        ExtractProposalsCommand,
    )
    from domain_kernel.discovery.application.protocols.coordinated_strategy import (
        CoordinatedStrategy,
    )
    from domain_kernel.discovery.application.protocols.extraction_transaction import (
        ExtractionTransaction,
    )
    from domain_kernel.discovery.application.protocols.history_access import HistoryAccess
    from domain_kernel.discovery.application.protocols.read_discovery_evidence import (
        ReadDiscoveryEvidence,
    )
    from domain_kernel.discovery.application.services.request_recorder import RequestRecorder
    from domain_kernel.discovery.application.settings.extraction_settings import ExtractionSettings
    from domain_kernel.discovery.application.value_objects.execution_key import ExecutionKey
    from domain_kernel.discovery.domain.value_objects.discovery_coverage import DiscoveryCoverage
    from domain_kernel.discovery.domain.value_objects.discovery_prompt import DiscoveryPrompt
    from domain_kernel.discovery.domain.value_objects.interpretation_context import (
        InterpretationContext,
    )
    from domain_kernel.reference_packs.api.packs import ReferencePack
    from domain_kernel.shared.application.idempotency.clock import Clock
    from domain_kernel.shared.application.protocols.unit_of_work_factory import UnitOfWorkFactory
    from domain_kernel.shared.json_value import JsonValue
    from domain_kernel.sources.domain.models import Evidence


_LEASE_RENEW_INTERVAL = 20
_SCHEMA_FRAME = TypeAdapter(dict[str, object])


@final
class ExtractProposalsService(ExtractProposals):
    """Read exact evidence and persist an immutable draft before returning it."""

    def __init__(
        self,
        *,
        settings: ExtractionSettings,
        custom: CoordinatedStrategy | None = None,
        evidence: ReadDiscoveryEvidence,
        resources: UnitOfWorkFactory[ExtractionTransaction],
    ) -> None:
        """Bind the original client's gateway and repositories."""
        self._settings = settings
        self._custom = custom
        self._guidance = GuidanceAccess(actor=settings.actor, authority=settings.authority)
        self._evidence = evidence
        self._resources = resources

    @override
    def for_discovery(self) -> ExtractProposalsService:
        """Apply v23 limits only to the coordinated workflow, not standalone extraction."""
        limits = self._settings
        explicit = limits.explicit_limits
        output, proposals = SchemaDiscoveryPolicy.consolidation_limits(
            explicit=explicit,
            output=limits.max_output_bytes,
            proposals=limits.max_proposals,
        )
        return ExtractProposalsService(
            settings=replace(
                limits,
                max_attempts=limits.max_attempts if "max_attempts" in explicit else 1,
                max_proposals=proposals,
                max_output_bytes=output,
            ),
            custom=self._custom,
            evidence=self._evidence,
            resources=self._resources,
        )

    @override
    def require_guidance(self, *, prompt: DiscoveryPrompt) -> None:
        """Custom instructions and questions require durable workflow storage."""
        self._guidance.require_retention(prompt=prompt, enabled=self._settings.retain_guidance)

    @override
    def require_discovery(self, *, reinvocation: bool = False) -> None:
        """Check the selected reader declaration or structured gateway capability."""
        if self._custom is not None:
            if self._settings.descriptor is None:
                raise AdmissionService.refusal()
            self._settings.descriptor.require_compatible(reinvocation=reinvocation)
            return
        gateway = self._settings.gateway
        if (
            not isinstance(gateway, SchemaDiscoveryGateway)
            or gateway.supports_schema_discovery is not True
        ):
            raise MissingCapabilityError(
                message="Configure a gateway that supports structured schema discovery."
            )

    @property
    @override
    def workflow_profile(self) -> str | None:
        """The execution profile of the configured staged gateway, when available."""
        gateway = self._settings.gateway
        return gateway.discovery_profile if isinstance(gateway, ProfiledDiscoveryGateway) else None

    @property
    @override
    def history(self) -> HistoryAccess:
        """Require client-owned private keys and the selected gateway binding."""
        if self._settings.history is None:
            raise MissingCapabilityError(message="Configure discovery history through the client.")
        return self._settings.history

    def _stage_attempts(self) -> int:
        """Use the same effective attempt limit in the run and the reader."""
        policy = self._settings
        attempts = (
            policy.max_attempts
            if "max_attempts" in policy.explicit_limits
            else SchemaDiscoveryPolicy.DISCOVERY_STAGE_ATTEMPTS
        )
        if isinstance(policy.gateway, DiscoveryStageLimits):
            ceiling = policy.gateway.discovery_stage_attempts
            if ceiling is not None:
                if type(ceiling) is not int or ceiling < 1:
                    raise ValueError("Supply a positive gateway stage attempt limit.")
                attempts = min(attempts, ceiling)
        return attempts

    @override
    def execution_policy(self, *, key: ExecutionKey) -> ExecutionProfile:
        """Capture the compact strategy's effective policy without gateway secrets."""
        policy = self._settings
        attempts = self._stage_attempts()
        stage = policy.limits["discovery.max_attempts"]
        if stage.effective != attempts:
            stage = replace(
                stage,
                constraints=(
                    *stage.constraints,
                    LimitConstraint(path="gateway.discovery_stage_attempts", value=attempts),
                ),
            )
        limits = LimitReport(
            records=tuple(
                stage if record.path == stage.path else record
                for record in policy.limits
                if record.path.startswith(("discovery.", "inference.", "gateway."))
                and record.path != "inference.max_input_bytes"
            )
        )
        delivery = key.fingerprint(
            "delivery",
            (
                SchemaDiscoveryPolicy.SCHEMA_V23,
                self.history.profile()
                if policy.descriptor is None
                else RecordCodec.to_value(value=policy.descriptor),
                self.history.routing(),
                attempts,
                RecordCodec.to_value(value=limits),
                policy.max_output_bytes,
                policy.max_proposals,
            ),
        )

        return ExecutionProfile(
            identity=key.fingerprint("policy", (delivery, policy.max_input_bytes)),
            delivery=delivery,
            input_bytes=policy.max_input_bytes,
            limits=limits,
        )

    @property
    def _proposal_batch_size(self) -> int | None:
        """The per-batch proposal limit for a gateway with batched persistence."""
        gateway = self._settings.gateway
        if isinstance(gateway, BatchedProposalGateway) and gateway.batch_proposals:
            return self._settings.max_proposals

        return None

    @asynccontextmanager
    async def _transaction(self) -> AsyncGenerator[ExtractionTransaction]:
        """Open the exact extraction transaction and always release its resources."""
        async with self._resources() as transaction, transaction.begin():
            yield transaction

    @override
    async def extract(self, *, command: ExtractProposalsCommand) -> DiscoveryDraft:
        """Return a validated result or a stored replay for the same requested extraction."""
        actor = command.actor
        context = command.context
        source_revisions = command.source_revisions
        additional_instructions = command.additional_instructions
        prompt_override = command.prompt_override
        idempotency_key = command.idempotency_key
        on_progress = command.on_progress

        TextValidation.require_text(value=actor, field="Actor")
        revisions = SequenceValidation.snapshot_sequence(
            items=source_revisions,
            item_type=SourceRevision,
            field="Source revisions",
        )
        if not revisions or len(set(revisions)) != len(revisions):
            raise ValueError("Select distinct exact source revisions")

        if any(item.project_id != context.scope.project_id for item in revisions):
            raise ScopeMismatchError

        schema = StructuredOutput.response_schema()
        prompt = Prompts.capture_prompt(
            additional_instructions=additional_instructions,
            prompt_override=prompt_override,
            schema_json=schema,
        )

        return await self.extract_captured(
            command=ExtractCapturedProposalsCommand(
                actor=actor,
                idempotency_key=idempotency_key,
                request=ExtractionRequest(
                    context=context,
                    revisions=revisions,
                    prompt=prompt,
                    schema=schema,
                    callback=on_progress,
                ),
            ),
        )

    @override
    async def extract_captured(self, *, command: ExtractCapturedProposalsCommand) -> DiscoveryDraft:
        """Recover or execute a request with its original schema, prompt and context."""
        actor = command.actor
        idempotency_key = command.idempotency_key
        request = command.request

        self.require_guidance(prompt=request.prompt)
        context = request.context
        invocation = Invocation.resolve(
            project_id=context.scope.project_id,
            model_id=context.scope.model_id,
            operation="extract_proposals",
            actor=actor,
            key=idempotency_key,
            intent=DiscoveryIntent.extraction(
                revisions=request.revisions,
                prompt=request.prompt,
                schema_version=request.schema_version,
                sources=tuple(item.id for item in request.schema_sources)
                if request.schema_sources is not None
                else None,
            ),
        )

        async with self._transaction() as transaction:
            await AdmissionService.check_repair(
                transaction=transaction, owner=command.owner, prior=request.schema_prior
            )
            lease = await transaction.operations.claim(invocation=invocation, owner=uuid4().hex)
            if isinstance(lease, OperationOutcome):
                return await self._restore_draft(
                    transaction=transaction, lease=lease, request=request
                )

            lease_clock = (
                AdmissionService.lease_clock(transaction=transaction) if command.owner else None
            )

        leased = _LeasedExtraction(invocation=invocation, lease=lease)

        try:
            owner = command.owner
            draft = await self._captured_result(
                command=command, leased=leased, lease_clock=lease_clock
            )

            if owner is not None:
                self._guidance.require_processing(owner.run.snapshot.id.value)
            admitted = None
            async with self._transaction() as transaction:
                if owner is not None:
                    admitted, draft = await AdmissionService.admit(
                        transaction=transaction, owner=owner, draft=draft, invocation=invocation
                    )
                batch_size = (
                    self._proposal_batch_size
                    if not (draft.relationship_bindings or draft.schema_mappings)
                    else None
                )
                if batch_size is None:
                    await transaction.extraction.complete(draft=draft)
                else:
                    await transaction.extraction.complete(draft=draft, batch_size=batch_size)

                await transaction.operations.complete(
                    invocation=invocation,
                    lease=leased.lease,
                    outcome=OperationOutcome(
                        resource_kind="discovery_draft",
                        resource_id=draft.id.value,
                        # Per-source checkpoints have their own run and source binding.
                        resource_version=Hashing.hash_bytes(
                            content=RecordCodec.encode(value=draft)
                        ).value
                        if request.run_id is None or request.schema_sources is not None
                        else None,
                    ),
                )
                if owner is not None:
                    await AdmissionService.fence(transaction=transaction, owner=owner)
                    self._guidance.require_processing(owner.run.snapshot.id.value)
                    owner.clock.require_run(owner.run)
                    AdmissionService.require_unexpired(
                        clock=AdmissionService.lease_clock(transaction=transaction),
                        owner=owner,
                        leased=leased,
                    )
            if owner is not None and admitted is not None:
                owner.run = admitted
        except BaseException:
            with suppress(StaleStateError):
                async with self._transaction() as transaction:
                    await transaction.operations.release(invocation=invocation, lease=leased.lease)

            raise

        if request.callback is not None:
            request.callback(
                DiscoveryProgress(
                    scope=context.scope,
                    run_id=draft.run_id,
                    stage=RunStatus.NEEDS_REVIEW,
                    completed=len(request.revisions),
                    total=len(request.revisions),
                )
            )

        return draft

    async def _restore_draft(
        self,
        *,
        transaction: ExtractionTransaction,
        lease: OperationOutcome,
        request: ExtractionRequest,
    ) -> DiscoveryDraft:
        """Reuse only an authorized result with the same captured revisions and prompt."""
        if lease.resource_kind != "discovery_draft":
            raise StaleStateError(message="Inspect the stored extraction outcome.")

        restored = await transaction.extraction.draft(
            identifier=DiscoveryDraftId(value=lease.resource_id),
            scope=request.context.scope,
        )
        self._guidance.require_read(prompt=restored.prompt, run_id=restored.run_id)
        if (
            tuple(restored.source_revisions) != request.revisions
            or restored.prompt.additional_instructions != request.prompt.additional_instructions
            or restored.prompt.prompt_override != request.prompt.prompt_override
        ):
            raise StaleStateError(message="The extraction differs from the original request.")
        return restored

    async def _captured_result(
        self,
        *,
        command: ExtractCapturedProposalsCommand,
        leased: _LeasedExtraction,
        lease_clock: Clock | None,
    ) -> DiscoveryDraft:
        """Recover a sealed response or checkpoint one complete coordinated capture."""
        owner = command.owner
        if owner is not None:
            recovered = AdmissionService.recover(run=owner.run, invocation=leased.invocation)
            if recovered is not None:
                self._guidance.require_read(prompt=recovered.prompt, run_id=recovered.run_id)
                return recovered
        request = command.request
        recorder = None
        if owner is not None:
            ledger = owner.run.ledger
            if ledger is None or lease_clock is None:
                raise StaleStateError(
                    message="Start a new run to record managed discovery attempts."
                )
            key = await self.history.key(version=ledger.key_version)
            profile = self.execution_policy(key=key)
            if (
                ledger.profile.delivery != profile.delivery
                or ledger.profile.limits != profile.limits
            ):
                raise StaleStateError(
                    message="Resume with the original discovery execution policy."
                )

            def current_profile() -> ExecutionProfile:
                """Read the live gateway policy against the original execution key."""
                self.require_discovery()
                return self.execution_policy(key=key)

            writer = ExecutionWriter(
                lease_clock=lease_clock,
                owner=owner,
                extraction=leased,
                resources=self._resources,
                key=key,
                profile=profile,
                guidance=self._guidance,
                current_profile=current_profile,
            )
            recorder = ReaderRecorder(writer=writer, access=self.history)
            if request.schema_sources is not None:
                await writer.begin_stage(name="")
        draft = await self._with_lease(request=request, leased=leased, recorder=recorder)
        if owner is not None:
            async with self._transaction() as transaction:
                sealed = await AdmissionService.seal(
                    transaction=transaction,
                    owner=owner,
                    draft=draft,
                    leased=leased,
                    prior=command.request.schema_prior,
                )
            owner.run = sealed
        return draft

    async def _with_lease(
        self,
        *,
        request: ExtractionRequest,
        leased: _LeasedExtraction,
        recorder: ReaderRecorder | None,
    ) -> DiscoveryDraft:
        """Renew the exact extraction lease while captured provider work runs."""

        async def renew() -> None:
            """Renew the current lease in a short transaction before it expires."""
            async with self._transaction() as transaction:
                updated = await transaction.operations.renew(
                    invocation=leased.invocation, lease=leased.lease
                )

            leased.lease = updated

        return await LeaseRenewal.run(
            work=self._execute(request=request, leased=leased, recorder=recorder),
            renew=renew,
            interval=_LEASE_RENEW_INTERVAL,
        )

    async def _inputs(
        self, *, revisions: Sequence[SourceRevision], parents: tuple[DiscoveryDraft, ...] = ()
    ) -> tuple[InferenceInput, ...]:
        """Read captured evidence within the configured input byte budget."""
        inputs: list[InferenceInput] = []
        remaining = self._settings.max_input_bytes
        for revision in revisions:
            start = len(inputs)
            selection = continuation.ContinuationPolicy.selection(source=revision, parents=parents)
            if selection is not None and not selection.has_deferred:
                continue
            pinned = (
                tuple(dict.fromkeys(window.evidence for window in selection.deferred))
                if selection is not None
                else None
            )
            async for evidence in self._evidence(revision=revision, pinned=pinned):
                text = (
                    evidence.excerpt
                    if selection is None
                    else continuation.ContinuationPolicy.excerpt(
                        coverage=selection,
                        citation=evidence.evidence,
                        text=evidence.excerpt,
                    )
                )
                remaining -= len(text.encode())
                if remaining < 0:
                    raise ResourceLimitError(
                        message="Select a corpus within the inference input budget."
                    )

                inputs.append(
                    InferenceInput(
                        text=text,
                        evidence=(evidence.evidence,),
                        is_table=isinstance(evidence.part, ParsedTable),
                    )
                )

            if start == len(inputs):
                raise EvidenceUnavailableError

        if not inputs:
            raise EvidenceUnavailableError
        return tuple(inputs)

    @staticmethod
    def _check_processing(*, request: ExtractionRequest, corpus: tuple[Evidence, ...]) -> None:
        """Refuse a provider call on newly selected processing identities."""
        if request.processings is not None:
            selected = tuple(
                tuple(
                    dict.fromkeys(
                        item.processing.fingerprint for item in corpus if item.source == source
                    )
                )
                for source in request.revisions
            )
            expected = tuple(
                ()
                if (
                    choice := continuation.ContinuationPolicy.selection(
                        source=source,
                        parents=request.ancestry,
                    )
                )
                is not None
                and not choice.has_deferred
                else binding
                for source, binding in zip(request.revisions, request.processings, strict=True)
            )
            if selected != expected:
                raise StaleStateError(message="Reopen the original source processing for this run.")

    async def _execute(
        self,
        *,
        request: ExtractionRequest,
        leased: _LeasedExtraction,
        recorder: ReaderRecorder | None,
    ) -> DiscoveryDraft:
        """Reserve and extract the captured source frame into a validated draft."""
        invocation = leased.invocation
        context = request.context
        inputs = await self._inputs(revisions=request.revisions, parents=request.ancestry)
        corpus = tuple(citation for item in inputs for citation in item.evidence)
        self._check_processing(request=request, corpus=corpus)
        fingerprint = DiscoveryIntent.fingerprint(request=request, corpus=corpus)
        # Reclaiming a failed standalone lease must keep the same logical send identity.
        # An omitted operation key already receives a fresh identity in Invocation.resolve.
        run_id = request.run_id or DiscoveryRunId(
            value=Hashing.hash_json(
                value=RecordCodec.to_value(
                    value=(
                        context.scope,
                        invocation.operation,
                        invocation.actor,
                        invocation.idempotency_key,
                    )
                )
            ).value.removeprefix("sha256:")
        )
        intent = ExtractionIntent(
            id=DiscoveryDraftId(value=uuid4().hex),
            run_id=run_id,
            context=context,
            source_revisions=request.revisions,
            prompt=request.prompt,
            processing_fingerprint=fingerprint,
        )

        async with self._transaction() as transaction:
            await transaction.extraction.reserve(intent=intent)

        if request.schema_version == SchemaDiscoveryPolicy.SCHEMA_V23:
            if request.schema_sources is not None and self._custom is None:
                if recorder is not None and recorder.entered:
                    leased.issued = CoordinatedBatchPolicy.restore(
                        intent=intent, inputs=inputs, saved=recorder.writer.current.issued
                    )
                else:
                    leased.issued = CoordinatedBatchPolicy.issue(intent=intent, inputs=inputs)
            try:
                result = await self.discover_schema(
                    request=request, intent=intent, inputs=inputs, recorder=recorder
                )
            except BaseException as error:
                if recorder is not None:
                    await recorder.stopped(error=error)
                raise
            if recorder is not None and recorder.entered:
                if isinstance(result, ProposalSubmission):
                    await recorder.returned(submission=result)
                else:
                    await recorder.finish(outcome="returned")
            if isinstance(result, ProposalSubmission):
                if request.schema_sources is None:
                    raise AdmissionService.refusal()
                leased.submission = result
                return SubmissionService.template(intent=intent, submission=result)
            return result

        return await self.capture_observations(
            request=request, intent=intent, inputs=inputs, corpus=corpus
        )

    async def discover_schema(
        self,
        *,
        request: ExtractionRequest,
        intent: ExtractionIntent,
        inputs: tuple[InferenceInput, ...],
        recorder: ReaderRecorder | None = None,
    ) -> DiscoveryDraft | ProposalSubmission:
        """Draft and review the whole question set using its exact source inputs."""
        self.require_discovery()
        draft = DiscoveryDraft(
            id=intent.id,
            scope=intent.context.scope,
            run_id=intent.run_id,
            context=intent.context,
            source_revisions=intent.source_revisions,
            proposals=(),
            prompt=intent.prompt,
            processing_fingerprint=intent.processing_fingerprint,
            provenance=ExtractionProvenance(
                processing_fingerprint=intent.processing_fingerprint,
                extractor_id="domain-kernel/schema-discovery",
                extractor_version=SchemaDiscoveryPolicy.SCHEMA_V23,
            ),
        )
        if request.schema_sources is None:
            return draft

        if recorder is None:
            raise AdmissionService.refusal()
        if self._custom is not None:
            return await self._custom.execute(recorder=recorder, settings=self._settings)
        await recorder.compact(intent=intent)
        attempts = int(
            DispatchPolicy.limits(recorder.writer.ledger)["discovery.max_attempts"].effective or 0
        )

        call = partial(
            self._schema_call,
            recorder=recorder,
            attempts=attempts,
        )
        modeled = await CompactDiscovery(
            call=call,
            recorder=recorder,
            maximum=self._settings.max_proposals,
            max_input_bytes=self._settings.max_input_bytes,
            attempts=attempts,
        ).discover(intent=intent, draft=draft, inputs=inputs, previous=request.schema_prior)
        pack = await self._schema_reference_pack(context=intent.context)
        if pack is None or not modeled.proposals:
            return modeled

        prior_receipt = _SCHEMA_FRAME.validate_json(
            (request.schema_prior.schema_review_receipt if request.schema_prior else None) or "{}"
        )
        receipt = _SCHEMA_FRAME.validate_json(modeled.schema_review_receipt or "{}")
        cycle = receipt.get("repair_cycle") if prior_receipt.get("mapping_pending") else None

        try:
            compared = await schema_mapping.SchemaMapping(recorder=recorder).compare(
                draft=modeled,
                pack=pack,
                intent=intent,
                call=call,
                retry_cycle=cycle if isinstance(cycle, int) else None,
            )
        except (DispatchUncertainError, ReplayUnavailableError, InferenceTimeoutError):
            raise
        except (InferenceError, ResourceLimitError) as error:
            await recorder.validated(valid=False)
            if isinstance(error, DispatchDeniedError) and not error.retryable:
                raise
            return replace(
                modeled, schema_review_receipt=json.dumps({**receipt, "mapping_pending": True})
            )

        if (
            compared.proposals != modeled.proposals
            or compared.schema_questions != modeled.schema_questions
            or compared.schema_observations != modeled.schema_observations
        ):
            raise InferenceError(message="Reference comparison changed the frozen local draft.")

        return compared

    async def capture_observations(
        self,
        *,
        request: ExtractionRequest,
        intent: ExtractionIntent,
        inputs: tuple[InferenceInput, ...],
        corpus: tuple[Evidence, ...],
    ) -> DiscoveryDraft:
        """Decode and retain the source-backed bindings and proposals."""
        context = request.context
        fingerprint = intent.processing_fingerprint
        approved: tuple[JsonValue, ...] = tuple(
            {"name": item.name, "meaning": item.meaning, "kind": item.kind.value}
            for item in context.approved_definitions
        )
        context_json = CanonicalJson.encode(
            value={"description": context.model_description, "approved_meanings": approved},
        ).decode()
        policy = self._settings
        if (
            len(context_json.encode()) + sum(len(item.text.encode()) for item in inputs)
            > policy.max_input_bytes
        ):
            raise ResourceLimitError(
                message="Keep the interpretation context and corpus within the input budget."
            )

        if request.callback is not None:
            request.callback(
                DiscoveryProgress(
                    scope=context.scope,
                    run_id=intent.run_id,
                    stage=RunStatus.EXTRACTING,
                    completed=0,
                    total=len(request.revisions),
                )
            )

        response = await self._generate(
            request=ModelRequest(
                instructions=request.prompt.effective_instructions,
                inputs=inputs,
                response_schema_json=request.schema,
                request_id=intent.run_id.value,
                timeout_seconds=policy.timeout_seconds,
                max_output_tokens=int(policy.limits["inference.max_output_tokens"].effective or 0),
                context_json=context_json,
                discovery_output_bytes=policy.max_output_bytes,
                discovery_continuation=continuation.ContinuationPolicy.select_windows(
                    previous=request.ancestry[0], inputs=inputs
                )
                if request.ancestry
                else (),
                discovery_pending_concepts=continuation.ContinuationPolicy.pending_concepts(
                    ancestry=request.ancestry, context=context
                ),
                scope=context.scope,
                approved_concept_pins=tuple(
                    (item.name, item.id.value, item.revision)
                    for item in context.approved_definitions
                    if item.kind.value == "concept"
                ),
                approved_concept_aliases=tuple(
                    (item.name, tuple(item.aliases))
                    for item in context.approved_definitions
                    if item.kind.value == "concept" and item.aliases
                ),
            ),
        )
        if (
            len(response.output_json.encode())
            + len((response.discovery_binding_json or "").encode())
            > policy.max_output_bytes
        ):
            raise InferenceError(
                message="Keep the provider output within the configured byte budget."
            )

        provenance = ExtractionProvenance(
            processing_fingerprint=fingerprint,
            extractor_id="domain-kernel/structured-extractor",
            extractor_version=request.prompt.response_schema_version,
            provider_model_id=response.model_id,
            provider_endpoint=response.provider_endpoint,
            provider_request_id=response.provider_request_id,
            input_tokens=response.input_tokens,
            output_tokens=response.output_tokens,
        )
        bindings = ()
        if response.discovery_binding_json is None:
            gateway = self._settings.gateway
            if self.workflow_profile is not None and (
                not isinstance(gateway, BindingContractGateway) or gateway.binding_contract
            ):
                raise InferenceError(
                    message="The staged response is missing its endpoint bindings."
                )

            proposals = StructuredOutput.decode_proposals(
                output=response.output_json,
                context=context,
                corpus=corpus,
                provenance=provenance,
                max_proposals=policy.max_proposals if self._proposal_batch_size is None else None,
            )
        else:
            proposals, bindings = StructuredOutput.decode_bound_proposals(
                output=response.output_json,
                binding_json=response.discovery_binding_json,
                request=BoundProposalInput(
                    context=context,
                    inputs=inputs,
                    provenance=provenance,
                    run_id=intent.run_id,
                    max_proposals=policy.max_proposals,
                ),
            )

        coverage = self._decode_coverage(response=response, inputs=inputs)
        held, provisional = (
            StructuredOutput.decode_held_relationships(
                content=response.discovery_held_json, inputs=inputs, proposals=proposals
            )
            if response.discovery_held_json is not None
            else ((), {})
        )
        if request.ancestry:
            if not coverage:
                raise InferenceError(message="Use coverage receipts for a continuation draft.")

            coverage = continuation.ContinuationPolicy.merge_coverage(
                completed=coverage, previous=request.ancestry[0]
            )
            proposals, deferred = continuation.ContinuationPolicy.delta(
                proposals=proposals,
                ancestry=request.ancestry,
                context=context,
                provisional_holds=provisional,
            )
            held += deferred
        elif provisional:
            raise InferenceError(
                message="Check provisional dependencies in a linked discovery run."
            )

        return DiscoveryDraft(
            id=intent.id,
            scope=context.scope,
            run_id=intent.run_id,
            context=context,
            source_revisions=request.revisions,
            proposals=proposals,
            prompt=request.prompt,
            processing_fingerprint=fingerprint,
            provenance=provenance,
            relationship_bindings=bindings,
            coverage=coverage,
            held_relationships=held,
        )

    async def _schema_reference_pack(
        self,
        *,
        context: InterpretationContext,
    ) -> ReferencePack | None:
        """Read the exact reference pack pinned in the interpretation context."""
        if context.reference_pack is None:
            return None

        async with self._transaction() as transaction:
            if not isinstance(transaction, PackSelectionTransaction):
                raise MissingCapabilityError(
                    message="Resolve the captured reference pack for discovery."
                )

            pack = await transaction.packs.get(scope=context.scope)
            if pack is None or pack.pin != context.reference_pack:
                raise StaleStateError(message="The captured discovery reference pack has changed.")

        return pack

    async def _schema_call(  # noqa: PLR0913 - The request frame is part of replay identity.
        self,
        *,
        intent: ExtractionIntent,
        stage: str,
        instructions: str,
        schema: str,
        inputs: tuple[InferenceInput, ...],
        context_json: str,
        attempts: int,
        recorder: ReaderRecorder,
    ) -> ModelResponse:
        """Dispatch a stage using its captured prompt, schema, and replay identity."""
        policy = self._settings
        input_bytes = sum(len(item.text.encode()) for item in inputs)
        # Compact drafting has its own validation retries; each review pass gets one call.
        maximum = 1 if stage in SchemaDiscoveryPolicy.COMPACT_STAGES else attempts
        for attempt in range(maximum):
            if len(context_json.encode()) + input_bytes > policy.max_input_bytes:
                raise ResourceLimitError(
                    message="Keep the schema evidence and context within the input budget."
                )

            request = ModelRequest(
                request_id=f"{intent.run_id.value}/{stage}",
                inputs=inputs,
                context_json=context_json,
                instructions=instructions,
                response_schema_json=schema,
                provider_stage=stage,
                scope=intent.context.scope,
                timeout_seconds=policy.timeout_seconds,
                max_output_tokens=int(policy.limits["discovery.max_output_tokens"].effective or 0),
                discovery_output_bytes=policy.max_output_bytes,
            )

            try:
                delivery = recorder.start_stage(request=request)
                await delivery.begin(request=request)
                if stage == "schema-mapping":
                    try:
                        _ = delivery.timeout()
                    except DispatchDeniedError as error:
                        # Keep completed mapping batches when the next one cannot begin.
                        raise ResourceLimitError(message=str(error)) from error
                response = await delivery.verified(request=request) or await self._attempt(
                    request=delivery.correlated(request=request), recorder=delivery
                )
            except InferenceError as error:
                if not error.retryable or attempt + 1 == maximum:
                    raise
            else:
                break
        else:
            raise AssertionError("Configure at least one discovery attempt.")

        if AttemptPolicy.returned_bytes(response) > policy.max_output_bytes:
            raise InferenceError(
                message="Keep the schema response within the configured output budget."
            )

        return response

    def _decode_coverage(
        self, *, response: ModelResponse, inputs: tuple[InferenceInput, ...]
    ) -> tuple[DiscoveryCoverage, ...]:
        """Validate the provider's recorded omission coverage against the captured revisions."""
        return (
            omission_windows.OmissionWindowsPolicy.decode(
                content=response.discovery_coverage_json, inputs=inputs
            )
            if response.discovery_coverage_json is not None
            else ()
        )

    async def _generate(self, *, request: ModelRequest) -> ModelResponse:
        """Dispatch the exact captured request and honor the configured attempt limits."""
        attempts = self._settings.max_attempts
        for step in range(attempts):
            try:
                return await self._attempt(request=request)
            except InferenceError as error:
                if not error.retryable or step + 1 == attempts:
                    raise

        raise AssertionError("Inference policy must allow at least one attempt")

    async def _attempt(
        self, *, request: ModelRequest, recorder: RequestRecorder | None = None
    ) -> ModelResponse:
        """Record interruption and failure outside the transport timeout boundary."""
        try:
            response = await self._dispatch(request=request, recorder=recorder)
        except BaseException as error:
            if recorder is not None:
                await recorder.failed(error=error)
            raise
        if recorder is not None:
            await recorder.received(response=response)
        return response

    async def _dispatch(
        self, *, request: ModelRequest, recorder: RequestRecorder | None
    ) -> ModelResponse:
        """Call the gateway with the captured request timeout and validate its response."""
        gateway = (
            self._settings.gateway if recorder is None else self.history.bind(recorder=recorder)
        )
        if gateway is None:
            raise MissingCapabilityError(message="Configure a model gateway to extract proposals.")
        try:
            async with asyncio.timeout(delay=request.timeout_seconds if recorder is None else None):
                response = await gateway.generate(request=request)

            RuntimeTypeValidation.require_exact(
                value=response, expected=ModelResponse, field="Provider response"
            )
        except TimeoutError:
            raise InferenceTimeoutError(timeout_seconds=request.timeout_seconds) from None
        except OSError:
            raise DispatchUncertainError(
                message="Check delivery with the inference provider before retrying."
            ) from None
        except (TypeError, ValueError, RuntimeError):
            raise InferenceError(
                message="Check the inference provider configuration and response."
            ) from None

        return response
