"""Python SDK entry point for configuration and workspace selection."""

from __future__ import annotations

from typing import TYPE_CHECKING, final

from domain_kernel._composition import (
    ClientIntegrations,
    artifact_destinations,
    configuration_report,
    open_projects,
    select_custom_reader,
    source_runtime,
    transaction_resources,
)
from domain_kernel._gateway_binding import bind_gateway
from domain_kernel._history_access import WorkspaceHistoryAccess
from domain_kernel._settings import load_settings
from domain_kernel.configuration import FilesystemReader
from domain_kernel.discovery.application.settings.extraction_settings import ExtractionSettings
from domain_kernel.discovery.infrastructure.workspace_inference_access import (
    WorkspaceInferenceAccess,
)
from domain_kernel.modeling.application.validation import CompositeModelValidator
from domain_kernel.modeling.domain.snapshots import PublicationRules
from domain_kernel.project import Project
from domain_kernel.projects.application.commands.create_project import CreateProject
from domain_kernel.publication.domain.authority import DEFAULT_ACTOR, Principal
from domain_kernel.reference_packs.application.catalog import Catalog
from domain_kernel.reference_packs.domain.errors.reference_pack_not_found_error import (
    ReferencePackNotFoundError,
)
from domain_kernel.shared.application.results.page import Page
from domain_kernel.shared.errors.missing_capability_error import MissingCapabilityError
from domain_kernel.shared.validators.text_validation import TextValidation
from domain_kernel.sources.infrastructure.filesystem_reader import FilesystemSourceReader

if TYPE_CHECKING:
    from domain_kernel.configuration import ConfigurationInput
    from domain_kernel.diagnostics import ConfigurationReport, DatabaseInspection
    from domain_kernel.projects.domain.project_info import ProjectInfo
    from domain_kernel.reference_packs.api.packs import ReferencePack
    from domain_kernel.shared.application.results.page_cursor import PageCursor


@final
class Client:
    """Configure SDK resources and access projects by their stable names."""

    def __init__(
        self,
        *,
        config: ConfigurationInput | None = None,
        actor: str = DEFAULT_ACTOR,
        integrations: ClientIntegrations | None = None,
    ) -> None:
        """Capture settings and host integrations without database I/O."""
        self._settings = load_settings(config=config)
        config_value = self._settings.configuration
        self._principal = Principal(
            actor=actor,
            level=config_value.authorization.level,
            default_store=config_value.storage.artifact_store.name,
        )
        self._publication_rules = PublicationRules(
            allow_reviewed_nonblocking_questions=(
                self._settings.configuration.publication.allow_reviewed_nonblocking_questions
            ),
        )
        self._integrations = ClientIntegrations() if integrations is None else integrations
        custom_reader = select_custom_reader(
            pipeline=self._integrations.discovery_pipeline, gateway=config_value.model_gateway
        )
        self._validator = CompositeModelValidator(semantic=self._integrations.validators)
        self._resources = transaction_resources(settings=self._settings)
        self._artifact_destinations = artifact_destinations(
            settings=self._settings, integrations=self._integrations
        )
        self._source_runtime = source_runtime(
            actor=self._principal.actor,
            settings=self._settings,
            integrations=self._integrations,
        )
        gateway = self._settings.configuration.model_gateway
        policy = self._settings.configuration.inference
        access = WorkspaceInferenceAccess(
            resources=self._resources,
            policy=policy,
            actor=self._principal.actor,
            authority=self._integrations.data_authority,
            responses=config_value.retention.model_responses,
            requests=config_value.retention.model_requests,
            state_directory=self._settings.base_dir / ".domain-kernel" / "inference",
        )
        bound = None if gateway is None else bind_gateway(gateway=gateway, access=access)
        self._configuration_report = configuration_report(
            settings=self._settings,
            runtime=self._source_runtime,
            gateway=bound,
            custom_reader=custom_reader,
            artifact_stores=tuple(self._artifact_destinations),
        )
        self._extraction_settings = (
            None
            if bound is None and custom_reader is None
            else ExtractionSettings(
                gateway=bound,
                descriptor=custom_reader,
                history=WorkspaceHistoryAccess(gateway=bound, access=access),
                timeout_seconds=policy.call_timeout_seconds,
                limits=self._configuration_report.limits,
                max_attempts=policy.max_attempts,
                max_input_bytes=policy.max_input_bytes,
                max_output_bytes=policy.max_output_bytes,
                max_proposals=policy.max_proposals,
                retain_guidance=config_value.retention.discovery_guidance,
                actor=self._principal.actor,
                authority=self._integrations.data_authority,
                explicit_limits=frozenset(policy.model_fields_set),
            )
        )

    @property
    def actor(self) -> str:
        """Return the single principal inherited by this client's handles."""
        return self._principal.actor

    def inspect_configuration(self) -> ConfigurationReport:
        """Return the captured redacted configuration without I/O."""
        return self._configuration_report

    async def inspect_database(self) -> DatabaseInspection:
        """Check the selected SQLite database without initializing or repairing it.

        This maintenance operation validates every registered record family.
        Its result describes one snapshot and cannot authorize a later write.
        """
        return await self._resources.sqlite().inspect()

    async def initialize_database(self) -> None:
        """Initialize an empty SQLite location or verify an existing generation.

        Raises:
            DatabaseCompatibilityError: The selected database cannot be safely used.
            UnsupportedCapabilityError: The selected adapter requires external setup.
        """
        await self._resources.sqlite().initialize()

    async def create_project(
        self,
        *,
        display_name: str | None = None,
        name: str | None = None,
    ) -> Project:
        """Create a project and return its stable workspace handle."""
        async with open_projects(resources=self._resources) as projects:
            info = await projects.create(
                command=CreateProject(
                    actor=self._principal.actor, display_name=display_name, name=name
                )
            )
        return Project(
            info=info,
            resources=self._resources,
            publication_rules=self._publication_rules,
            principal=self._principal,
            source_runtime=self._source_runtime,
            source_limits=self._source_runtime.source_limits,
            inference_limits=self._configuration_report.limits,
            extraction_settings=self._extraction_settings,
            discovery_pipeline=self._integrations.discovery_pipeline,
            similarity_scorer=self._integrations.similarity_scorer,
            artifact_destinations=self._artifact_destinations,
            validator=self._validator,
        )

    async def get_project(self, *, name: str) -> Project:
        """Open an existing project by exact name."""
        async with open_projects(resources=self._resources) as projects:
            info = await projects.get(name=name)
        return Project(
            info=info,
            resources=self._resources,
            publication_rules=self._publication_rules,
            principal=self._principal,
            source_runtime=self._source_runtime,
            source_limits=self._source_runtime.source_limits,
            inference_limits=self._configuration_report.limits,
            extraction_settings=self._extraction_settings,
            discovery_pipeline=self._integrations.discovery_pipeline,
            similarity_scorer=self._integrations.similarity_scorer,
            artifact_destinations=self._artifact_destinations,
            validator=self._validator,
        )

    async def list_projects(
        self,
        *,
        limit: int = 50,
        cursor: PageCursor | None = None,
    ) -> Page[ProjectInfo]:
        """Page through the available projects."""
        async with open_projects(resources=self._resources) as projects:
            return await projects.list(limit=limit, cursor=cursor)

    def _catalog(self) -> Catalog | None:
        config = self._settings.configuration
        approved = config.reference_packs
        if approved is None:
            return None
        if not isinstance(approved.reader, FilesystemReader):
            raise MissingCapabilityError(
                message="Configure a reader for the selected catalog backend"
            )
        return Catalog(
            reader=FilesystemSourceReader(root=self._settings.base_dir / approved.reader.root),
            max_bytes=config.processing.max_source_bytes,
            max_entries=config.source_selection.max_listing_entries,
        )

    async def get_reference_pack(self, *, key: str, version: str) -> ReferencePack:
        """Load the exact approved catalog pack and dependency pins."""
        TextValidation.require_text(value=key, field="Pack key")
        TextValidation.require_text(value=version, field="Pack version")
        catalog = self._catalog()
        if catalog is None:
            raise ReferencePackNotFoundError
        return await catalog.get(key=key, version=version)

    async def list_reference_packs(
        self,
        *,
        limit: int = 50,
        cursor: PageCursor | None = None,
    ) -> Page[ReferencePack]:
        """Page the exact available versions in the selected catalog."""
        if type(limit) is not int or limit < 1:
            raise ValueError("Use a positive catalog page size")
        catalog = self._catalog()
        if catalog is None:
            return Page(items=(), next_cursor=None)
        return await catalog.list(limit=limit, cursor=cursor)
