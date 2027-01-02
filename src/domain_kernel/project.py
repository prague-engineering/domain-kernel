"""Public handle for a scoped project and its model workspaces."""

from __future__ import annotations

from typing import TYPE_CHECKING, final, overload

from domain_kernel._composition import open_models
from domain_kernel.discovery.api.coordinated_reader import CoordinatedReader
from domain_kernel.discovery.application.factories.discovery_resources import DiscoveryResources
from domain_kernel.discovery.application.services.extract_proposals_service import (
    ExtractProposalsService,
)
from domain_kernel.limits import document_limits
from domain_kernel.modeling.api.model import Model
from domain_kernel.modeling.application.commands.create_model import CreateModel
from domain_kernel.publication.domain.authority import DEFAULT_PRINCIPAL, Principal
from domain_kernel.shared.errors.missing_capability_error import MissingCapabilityError
from domain_kernel.shared.validators.runtime_type_validation import RuntimeTypeValidation
from domain_kernel.shared.validators.sequence_validation import SequenceValidation
from domain_kernel.sources.application.batch import SourceBatch
from domain_kernel.sources.application.contracts import (
    ParsedSource,
    SourceFolder,
    SourceInput,
    Statement,
    document_input,
    document_names,
)
from domain_kernel.sources.application.document_parsing import profile_limits
from domain_kernel.sources.application.service import CaptureRequest, Sources
from domain_kernel.sources.domain.models import Source

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from domain_kernel._removal import PayloadService
    from domain_kernel.bundles import DomainModelBundle
    from domain_kernel.discovery.api.discovery_pipeline import DiscoveryPipeline
    from domain_kernel.discovery.application.protocols.extract_proposals import ExtractProposals
    from domain_kernel.discovery.application.results.model_response import ModelResponse
    from domain_kernel.discovery.application.settings.extraction_settings import ExtractionSettings
    from domain_kernel.discovery.domain.identifiers.discovery_run_id import DiscoveryRunId
    from domain_kernel.limits import LimitReport
    from domain_kernel.modeling.application.exports import ExportDestination
    from domain_kernel.modeling.application.validation import CompositeModelValidator
    from domain_kernel.modeling.domain.enums.model_kind import ModelKind
    from domain_kernel.modeling.domain.models import ModelInfo
    from domain_kernel.modeling.domain.snapshots import PublicationRules
    from domain_kernel.projects.domain.identifiers.project_id import ProjectId
    from domain_kernel.projects.domain.project_info import ProjectInfo
    from domain_kernel.reconciliation.application.ports import SimilarityScorer
    from domain_kernel.reference_packs.api.packs import ReferencePack
    from domain_kernel.retained_data import (
        PayloadReference,
        RemovalPlan,
        RemovalResult,
        RetainedData,
    )
    from domain_kernel.shared.application.protocols.catalog_transaction import CatalogTransaction
    from domain_kernel.shared.application.protocols.unit_of_work_factory import UnitOfWorkFactory
    from domain_kernel.shared.application.results.page import Page
    from domain_kernel.shared.application.results.page_cursor import PageCursor
    from domain_kernel.shared.domain.entities.audit_record import AuditRecord
    from domain_kernel.shared.domain.value_objects.model_version import ModelVersion
    from domain_kernel.sources.application.contracts import (
        BatchIngestionResult,
        CopyTo,
        SourceDescriptor,
    )
    from domain_kernel.sources.application.service import SourceRuntime
    from domain_kernel.sources.domain.identifiers.source_id import SourceId
    from domain_kernel.sources.domain.identifiers.source_revision_id import SourceRevisionId
    from domain_kernel.sources.domain.models import (
        Evidence,
        EvidenceContent,
        IngestedSource,
        OriginalCopy,
        SourceProfile,
        SourceRevision,
    )


@final
class Project:
    """Access a project's named modeling workspaces and durable audit history."""

    def __init__(  # noqa: PLR0913 - Exact workspace and configured capabilities.
        self,
        *,
        info: ProjectInfo,
        resources: UnitOfWorkFactory[CatalogTransaction],
        publication_rules: PublicationRules,
        principal: Principal = DEFAULT_PRINCIPAL,
        source_runtime: SourceRuntime | None = None,
        source_limits: LimitReport | None = None,
        inference_limits: LimitReport | None = None,
        discovery_pipeline: DiscoveryPipeline | None = None,
        extraction_settings: ExtractionSettings | None = None,
        similarity_scorer: SimilarityScorer | None = None,
        artifact_destinations: Mapping[str, ExportDestination] | None = None,
        validator: CompositeModelValidator | None = None,
    ) -> None:
        """Bind loaded project identity to the client's resource factory."""
        self._info = info
        self._principal = principal
        self._resources = resources
        self._publication_rules = publication_rules
        self._source_runtime = source_runtime
        self._source_limits = source_limits
        self._inference_limits = inference_limits
        self._discovery_pipeline = discovery_pipeline
        self._extraction_settings = extraction_settings
        self._similarity_scorer = similarity_scorer
        self._artifact_destinations = artifact_destinations
        self._validator = validator

    @property
    def id(self) -> ProjectId:
        """Return the project's immutable identity."""
        return self._info.id

    @property
    def name(self) -> str:
        """Return the exact lookup name."""
        return self._info.name

    @property
    def display_name(self) -> str:
        """Return the label captured for this handle."""
        return self._info.display_name

    async def create_model(  # noqa: PLR0913 - Explicit public intent and stable names.
        self,
        *,
        kind: ModelKind,
        description: str,
        display_name: str | None = None,
        name: str | None = None,
        reference_pack: ReferencePack | None = None,
        copy_from: DomainModelBundle | None = None,
        dependencies: Sequence[ModelVersion] = (),
    ) -> Model:
        """Create an independent work area for the specified modeling intent."""
        async with open_models(resources=self._resources, project_id=self.id) as models:
            info = await models.create(
                command=CreateModel(
                    actor=self._principal.actor,
                    kind=kind,
                    reference_pack=reference_pack,
                    copy_from=copy_from,
                    dependencies=dependencies,
                    description=description,
                    display_name=display_name,
                    name=name,
                )
            )
        return Model(
            info=info,
            resources=self._resources,
            publication_rules=self._publication_rules,
            principal=self._principal,
            artifact_destinations=self._artifact_destinations,
            validator=self._validator,
            extraction=self._extraction(coordinated=True),
            discovery_pipeline=self._discovery_pipeline,
            inference_limits=self._inference_limits,
            data_authority=self._source_runtime.data_authority if self._source_runtime else None,
            similarity_scorer=self._similarity_scorer,
        )

    async def get_model(self, *, name: str) -> Model:
        """Reopen a model by its exact project-local name."""
        async with open_models(resources=self._resources, project_id=self.id) as models:
            info = await models.get(name=name)
        return Model(
            info=info,
            resources=self._resources,
            publication_rules=self._publication_rules,
            principal=self._principal,
            artifact_destinations=self._artifact_destinations,
            validator=self._validator,
            extraction=self._extraction(coordinated=True),
            discovery_pipeline=self._discovery_pipeline,
            inference_limits=self._inference_limits,
            data_authority=self._source_runtime.data_authority if self._source_runtime else None,
            similarity_scorer=self._similarity_scorer,
        )

    async def list_models(
        self,
        *,
        limit: int = 50,
        cursor: PageCursor | None = None,
    ) -> Page[ModelInfo]:
        """Page through this project's model metadata."""
        async with open_models(resources=self._resources, project_id=self.id) as models:
            return await models.list(limit=limit, cursor=cursor)

    def _extraction(self, *, coordinated: bool = False) -> ExtractProposals | None:
        settings = self._extraction_settings
        if settings is None or (settings.gateway is None and not coordinated):
            return None
        sources = self._sources()
        custom = None
        if self._discovery_pipeline is not None:
            custom = CoordinatedReader(pipeline=self._discovery_pipeline, sources=sources)
        return ExtractProposalsService(
            settings=settings,
            custom=custom,
            evidence=sources.iter_evidence,
            resources=DiscoveryResources(resources=self._resources).extraction,
        )

    def _sources(self) -> Sources:
        if self._source_runtime is None:
            raise MissingCapabilityError(message="Configure project source capabilities")
        return Sources(project_id=self.id, resources=self._resources, runtime=self._source_runtime)

    def inspect_document_limits(self, *, document: SourceDescriptor) -> LimitReport:
        """Inspect the selected format without reading the document or opening a parser."""
        if self._source_runtime is None:
            raise MissingCapabilityError(message="Configure project source capabilities")
        limits = self._source_runtime.applicable_limits(
            source=document,
            limits=document_limits(limits=self.source_limits, operation="ingest_document"),
        )
        if isinstance(document, (Statement, ParsedSource)):
            return limits
        parser = self._source_runtime.parsers.get(document.format)
        return profile_limits(parser=parser, descriptor=document, limits=limits)

    async def ingest_document(
        self,
        *,
        document: SourceDescriptor,
        name: str | None = None,
        display_name: str | None = None,
        retain_original: CopyTo | None = None,
        idempotency_key: str | None = None,
    ) -> IngestedSource:
        """Capture a new document with exact processing, coverage and provenance."""
        lookup, label = document_names(source=document, name=name, display_name=display_name)
        return await self._sources().ingest(
            actor=self._principal.actor,
            request=CaptureRequest(
                source=document,
                name=lookup,
                display_name=label,
                retain_original=retain_original,
                idempotency_key=idempotency_key,
                document_limits=document_limits(
                    limits=self.source_limits, operation="ingest_document"
                ),
            ),
        )

    async def ingest_document_revision(
        self,
        *,
        source: Source,
        document: SourceDescriptor,
        retain_original: CopyTo | None = None,
        idempotency_key: str | None = None,
    ) -> IngestedSource:
        """Capture against the inspected current identity, preserving both names."""
        RuntimeTypeValidation.require_exact(value=source, expected=Source, field="Inspected source")
        return await self._sources().ingest(
            actor=self._principal.actor,
            request=CaptureRequest(
                source=document,
                source_id=source.id,
                inspected=source,
                retain_original=retain_original,
                idempotency_key=idempotency_key,
                document_limits=document_limits(
                    limits=self.source_limits, operation="ingest_document_revision"
                ),
            ),
        )

    async def ingest_documents(
        self,
        *,
        documents: Sequence[SourceInput | SourceDescriptor] | None = None,
        folder: SourceFolder | None = None,
        max_concurrent_sources: int | None = None,
        max_files: int | None = None,
    ) -> BatchIngestionResult:
        """Capture either ordered explicit documents or one bounded folder selection."""
        if (documents is None) == (folder is None):
            raise ValueError("Supply exactly one of documents or folder")
        inputs: Sequence[SourceInput | SourceFolder]
        if folder is not None:
            RuntimeTypeValidation.require_exact(value=folder, expected=SourceFolder, field="Folder")
            inputs = (folder,)
        elif documents is not None and SequenceValidation.is_non_string_sequence(value=documents):
            inputs = tuple(document_input(item=item) for item in documents)
        else:
            raise TypeError("Supply a sequence of typed documents")
        if self._source_runtime is None:
            raise MissingCapabilityError(message="Configure project source capabilities")
        return await SourceBatch(
            project_id=self.id,
            resources=self._resources,
            runtime=self._source_runtime,
            sources=self._sources(),
            document_limits=document_limits(
                limits=self.source_limits,
                operation="ingest_documents",
                max_files=max_files,
                max_concurrent_sources=max_concurrent_sources,
            ),
        ).ingest(
            actor=self._principal.actor,
            inputs=inputs,
            max_concurrent_sources=max_concurrent_sources,
            max_files=max_files,
        )

    async def ingest_source(
        self,
        *,
        source: SourceDescriptor,
        display_name: str | None = None,
        name: str | None = None,
        retain_original: CopyTo | None = None,
        idempotency_key: str | None = None,
    ) -> IngestedSource:
        """Acquire a new named source and record its first immutable revision."""
        return await self._sources().ingest(
            actor=self._principal.actor,
            request=CaptureRequest(
                source=source,
                name=name,
                display_name=display_name,
                retain_original=retain_original,
                idempotency_key=idempotency_key,
            ),
        )

    @property
    def source_limits(self) -> LimitReport:
        """Read captured source ceilings and their origins without opening a reader."""
        if self._source_limits is None:
            raise MissingCapabilityError(message="Configure project source capabilities")
        return self._source_limits

    async def ingest_sources(
        self,
        *,
        sources: Sequence[SourceInput | SourceFolder],
        max_concurrent_sources: int | None = None,
        max_files: int | None = None,
    ) -> BatchIngestionResult:
        """Capture a bounded selection and ingest each distinct file independently."""
        if self._source_runtime is None:
            raise MissingCapabilityError(message="Configure project source capabilities")
        return await SourceBatch(
            project_id=self.id,
            resources=self._resources,
            runtime=self._source_runtime,
            sources=self._sources(),
        ).ingest(
            actor=self._principal.actor,
            inputs=sources,
            max_concurrent_sources=max_concurrent_sources,
            max_files=max_files,
        )

    async def ingest_source_revision(
        self,
        *,
        source_id: SourceId,
        source: SourceDescriptor,
        retain_original: CopyTo | None = None,
        idempotency_key: str | None = None,
    ) -> IngestedSource:
        """Accept exact bytes under an existing source identity."""
        return await self._sources().ingest(
            actor=self._principal.actor,
            request=CaptureRequest(
                source=source,
                source_id=source_id,
                retain_original=retain_original,
                idempotency_key=idempotency_key,
            ),
        )

    async def get_evidence(self, *, evidence: Evidence) -> EvidenceContent:
        """Resolve the exact recorded citation through its configured source provider."""
        return await self._sources().get_evidence(evidence=evidence)

    @overload
    async def get_source(self, *, name: str, source_id: None = None) -> Source: ...

    @overload
    async def get_source(self, *, source_id: SourceId, name: None = None) -> Source: ...

    async def get_source(
        self,
        *,
        name: str | None = None,
        source_id: SourceId | None = None,
    ) -> Source:
        """Read an exact source by its project-local name or ID."""
        return await self._sources().get(name=name, source_id=source_id)

    async def list_sources(
        self,
        *,
        limit: int = 50,
        cursor: PageCursor | None = None,
    ) -> Page[Source]:
        """List available source identities without opening originals."""
        return await self._sources().list(limit=limit, cursor=cursor)

    async def get_source_revision(
        self,
        *,
        source_id: SourceId,
        revision_id: SourceRevisionId,
    ) -> SourceRevision:
        """Read the exact immutable acquisition metadata."""
        return await self._sources().get_revision(source_id=source_id, revision_id=revision_id)

    async def list_source_revisions(
        self,
        *,
        source_id: SourceId,
        limit: int = 50,
        cursor: PageCursor | None = None,
    ) -> Page[SourceRevision]:
        """List the revisions recorded under one source ID."""
        return await self._sources().list_revisions(source_id=source_id, limit=limit, cursor=cursor)

    async def profile_source(
        self,
        *,
        revision: SourceRevision,
        processing_fingerprint: str | None = None,
    ) -> SourceProfile:
        """Read the latest profile or the profile for an exact processing capture."""
        return await self._sources().profile(
            actor=self._principal.actor,
            revision=revision,
            processing_fingerprint=processing_fingerprint,
        )

    def _payloads(self) -> PayloadService:
        from domain_kernel._journal_payloads import journals  # noqa: PLC0415
        from domain_kernel._removal import PayloadService  # noqa: PLC0415

        if self._source_runtime is None:
            raise MissingCapabilityError(message="Configure project source capabilities")
        selected = None if self._extraction_settings is None else self._extraction_settings.gateway
        return PayloadService(
            project=self.id,
            actor=self._principal.actor,
            resources=self._resources,
            runtime=self._source_runtime,
            journals=journals(gateway=selected),
        )

    async def inspect_retained_data(
        self, *, source_revision: SourceRevision | None = None, run_id: DiscoveryRunId | None = None
    ) -> RetainedData:
        """Locate scoped managed copies and distinguish structural and shared records."""
        return await self._payloads().inspect(
            revision=source_revision, run=None if run_id is None else run_id.value
        )

    async def plan_data_removal(self, *, targets: Sequence[PayloadReference]) -> RemovalPlan:
        """Inspect the consequences before choosing an idempotency key."""
        return await self._payloads().plan(targets=tuple(targets))

    async def remove_data(self, *, plan: RemovalPlan, idempotency_key: str) -> RemovalResult:
        """Apply or resume the exact authorized removal and verify its effects."""
        return await self._payloads().remove(plan=plan, key=idempotency_key)

    async def verify_data_removal(self, *, removal_id: str) -> RemovalResult:
        """Verify that the managed copies are no longer available."""
        return await self._payloads().verify(identity=removal_id)

    async def replay_response(self, *, payload: PayloadReference) -> ModelResponse:
        """Read one authorized journal payload without generating a response."""
        return await self._payloads().replay(target=payload)

    async def copy_source_original(
        self,
        *,
        revision: SourceRevision,
        destination: CopyTo,
        idempotency_key: str | None = None,
    ) -> OriginalCopy:
        """Copy or verify the exact captured file revision at an approved store."""
        return await self._sources().copy_original(
            actor=self._principal.actor,
            revision=revision,
            destination=destination,
            idempotency_key=idempotency_key,
        )

    async def get_audit_history(
        self,
        *,
        limit: int = 50,
        cursor: PageCursor | None = None,
    ) -> Page[AuditRecord]:
        """Inspect attributed events across this project and its models."""
        async with self._resources() as transaction, transaction.begin(read_only=True):
            return await transaction.audit.list(
                project_id=self.id,
                model_id=None,
                limit=limit,
                cursor=cursor,
            )
