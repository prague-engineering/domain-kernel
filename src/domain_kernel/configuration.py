"""Typed SDK configuration and environment references."""

from __future__ import annotations

import re
from collections.abc import Sequence
from enum import StrEnum
from ipaddress import ip_address
from pathlib import Path
from typing import Annotated, ClassVar, Literal, Self
from urllib.parse import urlsplit

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    InstanceOf,
    PrivateAttr,
    StrictBool,
    StringConstraints,
    TypeAdapter,
    ValidationError,
    ValidationInfo,
    field_validator,
    model_validator,
)
from pydantic.json_schema import SkipJsonSchema

from domain_kernel._configuration_file import configuration_failure, distinct_names, load_toml
from domain_kernel.authoring import UNSET, Unset
from domain_kernel.discovery.application.protocols.model_gateway import ModelGateway

type PositiveInt = Annotated[int, Field(strict=True, gt=0)]
type NonEmpty = Annotated[str, StringConstraints(pattern=r"\S")]


class ConfigurationModel(BaseModel):
    """Base for immutable, strictly validated settings."""

    model_config: ClassVar[ConfigDict] = ConfigDict(
        extra="forbid",
        frozen=True,
        strict=True,
        validate_default=True,
        revalidate_instances="always",
        hide_input_in_errors=True,
    )

    @field_validator("root", "path", "base_dir", "env_file", check_fields=False)
    @classmethod
    def _check_path(cls, value: str | Path | None) -> str | Path | None:
        if value is not None and (not str(value).strip() or "\x00" in str(value)):
            raise ValueError("Supply a valid settings path")
        return value


class Env(ConfigurationModel):
    """Reference an explicitly selected environment variable."""

    env: NonEmpty

    @field_validator("env")
    @classmethod
    def _check_key(cls, value: str) -> str:
        if "\x00" in value or "=" in value:
            raise ValueError("Supply a valid environment variable name")
        return value


class SQLite(ConfigurationModel):
    """Select an operator-managed SQLite database."""

    type: Literal["sqlite"] = Field(default="sqlite", init=False)
    path: str | Path = ".domain-kernel/state.sqlite3"


class PostgreSQL(ConfigurationModel):
    """Select a PostgreSQL connection supplied by the deployment."""

    type: Literal["postgresql"] = Field(default="postgresql", init=False)
    dsn: Env
    schema_name: NonEmpty = "domain_kernel"


type DatabaseConfiguration = Annotated[SQLite | PostgreSQL, Field(discriminator="type")]


class AwsProfile(ConfigurationModel):
    """Configure aws profile."""

    provider: Literal["aws_profile"] = Field(default="aws_profile", init=False)
    profile: NonEmpty


class AwsDefaultChain(ConfigurationModel):
    """Configure aws default chain."""

    provider: Literal["aws_default_chain"] = Field(default="aws_default_chain", init=False)


class AwsStatic(ConfigurationModel):
    """Configure aws static."""

    provider: Literal["aws_static"] = Field(default="aws_static", init=False)
    access_key_id: Env
    secret_access_key: Env
    session_token: Env | None = None


type AwsCredentials = Annotated[
    AwsProfile | AwsDefaultChain | AwsStatic,
    Field(discriminator="provider"),
]


class EntraClientSecret(ConfigurationModel):
    """Configure entra client secret."""

    provider: Literal["entra_client_secret"] = Field(default="entra_client_secret", init=False)
    tenant_id: str | Env
    client_id: str | Env
    client_secret: Env


class FilesystemReader(ConfigurationModel):
    """Configure filesystem reader."""

    type: Literal["filesystem"] = Field(default="filesystem", init=False)
    name: NonEmpty
    root: str | Path


class S3Reader(ConfigurationModel):
    """Configure s3 reader."""

    type: Literal["s3"] = Field(default="s3", init=False)
    name: NonEmpty
    bucket: NonEmpty
    prefix: str = ""
    region: str | None = None
    credentials: AwsCredentials


class SharePointReader(ConfigurationModel):
    """Configure share point reader."""

    type: Literal["sharepoint"] = Field(default="sharepoint", init=False)
    name: NonEmpty
    drive_id: NonEmpty
    root_item_id: NonEmpty
    credentials: EntraClientSecret


type ReaderConfiguration = Annotated[
    FilesystemReader | S3Reader | SharePointReader,
    Field(discriminator="type"),
]


class FilesystemStore(ConfigurationModel):
    """Configure filesystem store."""

    type: Literal["filesystem"] = Field(default="filesystem", init=False)
    name: NonEmpty
    root: str | Path


class S3Store(ConfigurationModel):
    """Configure s3 store."""

    type: Literal["s3"] = Field(default="s3", init=False)
    name: NonEmpty
    bucket: NonEmpty
    prefix: str = ""
    region: str | None = None
    credentials: AwsCredentials


type StoreConfiguration = Annotated[FilesystemStore | S3Store, Field(discriminator="type")]


class DoclingParser(ConfigurationModel):
    """Configure the optional local document converter."""

    type: Literal["docling"] = Field(default="docling", init=False)
    artifacts_path: str | Path | None = None
    ocr: StrictBool = False
    asr_model_path: str | Path | None = None
    xbrl_taxonomy_path: str | Path | None = None

    @model_validator(mode="after")
    def _ocr_assets(self) -> Self:
        if self.ocr and self.artifacts_path is None:
            raise ValueError("Configure local Docling OCR artifacts")
        return self


class RdfLibParser(ConfigurationModel):
    """Configure rdf lib parser."""

    type: Literal["rdflib"] = Field(default="rdflib", init=False)


class LocalProcessing(ConfigurationModel):
    """Approved local asset root and exact Docling parser and model fingerprint."""

    asset_root: str | Path | None = None
    document_parser_version: NonEmpty | None = None
    tokenizer_path: str | Path | None = None


class Parsers(ConfigurationModel):
    """Configure parsers."""

    documents: DoclingParser | None = None
    ontology: RdfLibParser | None = None


class Storage(ConfigurationModel):
    """Configure storage."""

    artifact_store: StoreConfiguration = Field(
        default_factory=lambda: FilesystemStore(name="artifacts", root=".domain-kernel/artifacts"),
    )
    additional_stores: Sequence[StoreConfiguration] = ()

    @field_validator("additional_stores")
    @classmethod
    def _freeze_stores(cls, value: Sequence[StoreConfiguration]) -> tuple[StoreConfiguration, ...]:
        return tuple(value)

    @model_validator(mode="after")
    def _unique_stores(self) -> Self:
        names = (store.name for store in (self.artifact_store, *self.additional_stores))
        distinct_names(names=names, category="store")
        return self


class InMemoryProcessing(ConfigurationModel):
    """Bound each document independently. Only Python None disables the parser clock."""

    mode: Literal["memory"] = Field(default="memory", init=False)
    max_source_bytes: PositiveInt = 64 * 1024 * 1024
    max_concurrent_sources: PositiveInt = 2
    max_expanded_bytes: PositiveInt = 256 * 1024 * 1024
    max_pages: PositiveInt = 1000
    max_table_cells: PositiveInt = 1_000_000
    max_tables: PositiveInt = 128
    parse_timeout_seconds: PositiveInt | None = 300


class DocumentCopyPolicy(StrEnum):
    """When Domain Kernel may copy an original into a managed store."""

    ON_REQUEST = "on_request"
    AUTOMATIC = "automatic"
    PROHIBITED = "prohibited"


class DataRetentionPolicy(ConfigurationModel):
    """Independent permissions for new managed copies and workflow inputs."""

    document_copies: DocumentCopyPolicy = DocumentCopyPolicy.ON_REQUEST
    extracted_text: StrictBool = False
    evidence_excerpts: StrictBool = False
    discovery_guidance: StrictBool = True
    model_requests: StrictBool = False
    model_responses: StrictBool = False

    @model_validator(mode="before")
    @classmethod
    def _legacy_copies(cls, data: object) -> object:
        supplied: object = data
        if not isinstance(data, dict) or "originals" not in data:
            return supplied
        values = TypeAdapter(dict[str, object]).validate_python(supplied)
        legacy = values.pop("originals")
        if type(legacy) is not bool or "document_copies" in values:
            raise ValueError("Choose document_copies or the legacy originals boolean once")
        values["document_copies"] = (
            DocumentCopyPolicy.AUTOMATIC if legacy else DocumentCopyPolicy.ON_REQUEST
        )
        return values

    @field_validator("document_copies", mode="before")
    @classmethod
    def _copy_policy(cls, value: object) -> object:
        return DocumentCopyPolicy(value) if type(value) is str else value

    @classmethod
    def confidential(cls) -> Self:
        """Forbid managed originals and custom discovery guidance."""
        return cls(document_copies=DocumentCopyPolicy.PROHIBITED, discovery_guidance=False)

    @classmethod
    def archive(cls) -> Self:
        """Keep originals, parsed content and evidence excerpts independently of model traffic."""
        return cls(
            document_copies=DocumentCopyPolicy.AUTOMATIC,
            extracted_text=True,
            evidence_excerpts=True,
        )

    def with_changes(  # noqa: PLR0913 - Each category has independent permission.
        self,
        *,
        document_copies: DocumentCopyPolicy | Unset = UNSET,
        extracted_text: bool | Unset = UNSET,
        evidence_excerpts: bool | Unset = UNSET,
        discovery_guidance: bool | Unset = UNSET,
        model_requests: bool | Unset = UNSET,
        model_responses: bool | Unset = UNSET,
    ) -> DataRetentionPolicy:
        """Build a validated policy without modifying this one."""
        return DataRetentionPolicy(
            document_copies=self.document_copies
            if isinstance(document_copies, Unset)
            else document_copies,
            extracted_text=self.extracted_text
            if isinstance(extracted_text, Unset)
            else extracted_text,
            evidence_excerpts=self.evidence_excerpts
            if isinstance(evidence_excerpts, Unset)
            else evidence_excerpts,
            discovery_guidance=self.discovery_guidance
            if isinstance(discovery_guidance, Unset)
            else discovery_guidance,
            model_requests=self.model_requests
            if isinstance(model_requests, Unset)
            else model_requests,
            model_responses=self.model_responses
            if isinstance(model_responses, Unset)
            else model_responses,
        )


class Retention(DataRetentionPolicy):
    """Compatibility constructor for configuration schema 1."""

    def __init__(
        self,
        *,
        originals: bool = False,
        extracted_text: bool = False,
        evidence_excerpts: bool = False,
    ) -> None:
        """Translate a legacy copy preference without enabling raw model storage."""
        originals = TypeAdapter(StrictBool).validate_python(originals)
        super().__init__(
            document_copies=DocumentCopyPolicy.AUTOMATIC
            if originals
            else DocumentCopyPolicy.ON_REQUEST,
            extracted_text=extracted_text,
            evidence_excerpts=evidence_excerpts,
        )

    @property
    def originals(self) -> bool:
        """Whether to request an automatic copy."""
        return self.document_copies is DocumentCopyPolicy.AUTOMATIC


class SourceSelectionLimits(ConfigurationModel):
    """Configure source selection limits."""

    max_files: PositiveInt = 1000
    max_listing_entries: PositiveInt = 10000
    max_listing_depth: PositiveInt = 32
    listing_timeout_seconds: PositiveInt = 60


class InferenceDestination(ConfigurationModel):
    """One exact HTTP endpoint including its deployment and non-secret routing query."""

    url: NonEmpty
    deployment: NonEmpty

    @field_validator("deployment")
    @classmethod
    def _deployment(cls, value: str) -> str:
        if not re.fullmatch(r"[a-zA-Z0-9._:/-]+", value):
            raise ValueError("Select exactly one provider deployment")
        return value

    @field_validator("url")
    @classmethod
    def _url(cls, value: str) -> str:
        if not re.fullmatch(r"[!-~]+", value) or any(c in value for c in "@*#%\\"):
            raise ValueError("Use a complete, unambiguous endpoint without credentials")
        parsed = urlsplit(value)
        host = parsed.hostname
        if (
            not host
            or parsed.scheme not in {"https", "http"}
            or parsed.netloc.endswith(":")
            or parsed.port == 0
        ):
            raise ValueError("Supply the endpoint scheme, host and effective port")
        if not re.fullmatch(r"/[A-Za-z0-9_./~-]+", parsed.path) or any(
            s in {"", ".", ".."} for s in parsed.path[1:].split("/")
        ):
            raise ValueError("Supply the exact endpoint path")
        if "?" in value and not re.fullmatch(
            r"(?:api-version|deployment|model|version|region)=[A-Za-z0-9._-]+(?:&(?:api-version|deployment|model|version|region)=[A-Za-z0-9._-]+)*",
            parsed.query,
        ):
            raise ValueError("Use only explicit non-secret routing parameters")
        keys = [part.partition("=")[0] for part in parsed.query.split("&")]
        if len(set(keys)) != len(keys):
            raise ValueError("Do not duplicate routing parameters")
        cls._require_secure_host(scheme=parsed.scheme, host=host)
        authority = f"[{host}]" if ":" in host else host
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        suffix = f"?{parsed.query}" if parsed.query else ""
        return f"{parsed.scheme}://{authority}:{port}{parsed.path}{suffix}"

    @staticmethod
    def _require_secure_host(*, scheme: str, host: str) -> None:
        try:
            address = ip_address(host)
        except ValueError:
            if (
                not all(
                    re.fullmatch(r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?", part)
                    for part in host.split(".")
                )
                or host.rsplit(".", 1)[-1].isdigit()
            ):
                raise ValueError("Select an exact DNS name or numeric address") from None
            if scheme != "https":
                raise ValueError("Use HTTPS or a numeric loopback address") from None
        else:
            if not address.is_loopback and scheme != "https":
                raise ValueError("Remote inference requires HTTPS")

    @property
    def loopback(self) -> bool:
        """Whether the configured address is a literal loopback IP."""
        try:
            return ip_address(urlsplit(self.url).hostname or "").is_loopback
        except ValueError:
            return False


type Timeout = Annotated[float, Field(gt=0, allow_inf_nan=False)]


_TIMEOUT_MIGRATION = (
    "Replace inference.timeout_seconds with call_timeout_seconds for standalone calls "
    "or run_timeout_seconds for discovery across all stages and restarts. "
    "Set stage_timeout_seconds separately."
)


def _contains_retired_timeout(value: object) -> bool:
    return isinstance(value, dict) and "timeout_seconds" in value


class InferencePolicy(ConfigurationModel):
    """Configure inference policy."""

    authorized_remote_destinations: Sequence[InferenceDestination] = ()
    authorized_local_destinations: Sequence[InferenceDestination] = ()
    allow_loopback_http: StrictBool = False
    offline: StrictBool = False

    @field_validator("authorized_remote_destinations", "authorized_local_destinations")
    @classmethod
    def _freeze(cls, value: Sequence[InferenceDestination]) -> tuple[InferenceDestination, ...]:
        return tuple(value)

    @model_validator(mode="after")
    def _routes(self) -> Self:
        if any(route.loopback for route in self.authorized_remote_destinations):
            raise ValueError("Select a loopback address as a local destination")
        if any(not route.loopback for route in self.authorized_local_destinations):
            raise ValueError("Use a numeric loopback IP for local inference")
        if self.offline and self.authorized_remote_destinations:
            raise ValueError("Remove remote destinations for offline processing")
        return self

    @model_validator(mode="before")
    @classmethod
    def _removed_timeout(cls, value: object) -> object:
        if _contains_retired_timeout(value):
            raise ValueError(_TIMEOUT_MIGRATION)
        return value

    call_timeout_seconds: Timeout | None = 300.0
    stage_timeout_seconds: Timeout | None = 600.0
    run_timeout_seconds: Timeout | None = 2400.0
    max_calls_per_run: PositiveInt | None = 100
    max_concurrent_calls: PositiveInt = 1
    max_request_bytes: PositiveInt = 2 * 1024 * 1024
    max_output_tokens: PositiveInt = 2048
    max_attempts: PositiveInt = 3
    max_input_bytes: PositiveInt = 2 * 1024 * 1024
    max_output_bytes: PositiveInt = 128 * 1024
    max_proposals: PositiveInt = 64


class AuthorizationPolicy(ConfigurationModel):
    """Minimum attribution and authorization for each client operation."""

    require_explicit_actor: StrictBool = False
    require_publication_authorization: StrictBool = False

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        if self.require_publication_authorization and not self.require_explicit_actor:
            raise ValueError("Host publication authorization requires an explicit actor")
        return self

    @property
    def level(self) -> int:
        """Order the three valid configurations by their strength."""
        return int(self.require_explicit_actor) + int(self.require_publication_authorization)


class PublicationPolicy(ConfigurationModel):
    """Configure publication policy."""

    allow_reviewed_nonblocking_questions: StrictBool = True


class ReferencePackCatalog(ConfigurationModel):
    """Configure reference pack catalog."""

    reader: ReaderConfiguration  # Direct typed approved reader; no public fallback.


class ClientConfiguration(ConfigurationModel):
    """Configure the SDK while retaining host-owned runtime integrations."""

    schema_version: Literal[1] = Field(default=1, init=False)
    base_dir: str | Path = Field(default_factory=Path.cwd)
    env_file: str | Path | None = None
    database: DatabaseConfiguration = Field(default_factory=SQLite)
    readers: Sequence[ReaderConfiguration] = Field(
        default_factory=lambda: (FilesystemReader(name="inputs", root="."),),
    )
    reference_packs: ReferencePackCatalog | None = None
    parsers: Parsers = Field(default_factory=Parsers)
    storage: Storage = Field(default_factory=Storage)
    local_processing: LocalProcessing = Field(default_factory=LocalProcessing)
    processing: InMemoryProcessing = Field(default_factory=InMemoryProcessing)
    source_selection: SourceSelectionLimits = Field(default_factory=SourceSelectionLimits)
    retention: DataRetentionPolicy = Field(default_factory=DataRetentionPolicy)
    inference: InferencePolicy = Field(default_factory=InferencePolicy)
    model_gateway: SkipJsonSchema[InstanceOf[ModelGateway] | None] = Field(
        default=None,
        repr=False,
        exclude=True,
    )
    authorization: AuthorizationPolicy = Field(default_factory=AuthorizationPolicy)
    publication: PublicationPolicy = Field(default_factory=PublicationPolicy)

    _toml_path: Path | None = PrivateAttr(default=None)
    _database_explicit: bool = PrivateAttr(default=False)

    @model_validator(mode="before")
    @classmethod
    def _reject_serialized_gateway(cls, data: object, info: ValidationInfo) -> object:
        supplied: object = data
        if info.mode == "json" and isinstance(data, dict) and "model_gateway" in data:
            raise ValueError("Supply the gateway as a Python object")
        return supplied

    @field_validator("schema_version", mode="before")
    @classmethod
    def _exact_version(cls, value: object) -> int:
        # Literal[1] also accepts true and 1.0 by equality. Versions are exact integers.
        if type(value) is not int:
            raise ValueError("Supply the integer configuration schema version")
        return value

    @field_validator("model_gateway", mode="before")
    @classmethod
    def _check_gateway(cls, value: object) -> object:
        if value is not None and (
            isinstance(value, type)
            or not isinstance(value, ModelGateway)
            or not callable(value.generate)
        ):
            raise ValueError("Supply a ModelGateway instance")
        return value

    @field_validator("readers")
    @classmethod
    def _freeze_readers(
        cls, value: Sequence[ReaderConfiguration]
    ) -> tuple[ReaderConfiguration, ...]:
        return tuple(value)

    @model_validator(mode="after")
    def _check_bindings(self) -> Self:
        if self.local_processing != LocalProcessing() and self.parsers.documents is None:
            raise ValueError("Select the document parser to enforce its local asset settings")
        self._database_explicit = "database" in self.model_fields_set
        distinct_names(names=(reader.name for reader in self.readers), category="reader")
        if self.reference_packs is not None and self.reference_packs.reader not in self.readers:
            raise ValueError("Use a registered reader in the reference pack catalog")
        return self

    @classmethod
    def from_toml(
        cls,
        *,
        path: str | Path = "domain-kernel.toml",
        model_gateway: ModelGateway | None = None,
    ) -> Self:
        """Read a selected TOML configuration file."""
        selected, data = load_toml(
            path=path,
            validate_credentials=TypeAdapter(AwsCredentials | EntraClientSecret).validate_python,
            validate_store=TypeAdapter(StoreConfiguration).validate_python,
        )
        inference = data.get("inference")
        if isinstance(inference, dict) and "timeout_seconds" in inference:
            raise configuration_failure(
                path=("inference", "timeout_seconds"), message=_TIMEOUT_MIGRATION
            )
        if model_gateway is not None:
            data["model_gateway"] = model_gateway
        try:
            configuration = cls.model_validate(data)
        except ValidationError as error:
            raise configuration_failure(
                path=("config",),
                message="Check the values and bindings in the selected configuration",
            ) from error
        configuration._toml_path = selected  # noqa: SLF001 - Capture this instance's origin.
        return configuration

    def configuration_origin(self) -> tuple[Path | None, bool]:
        """Return the source path and original database field presence."""
        # A Pydantic copy with an update adds fields without rerunning validators.
        return self._toml_path, self._database_explicit or "database" in self.model_fields_set


type ConfigurationInput = str | Path | ClientConfiguration
