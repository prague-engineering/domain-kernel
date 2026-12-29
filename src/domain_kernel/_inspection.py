"""Describe the selected SDK adapters from captured values only."""

from __future__ import annotations

from typing import TYPE_CHECKING

from domain_kernel._configuration_limits import configuration_limits
from domain_kernel._gateway_binding import supplied_options
from domain_kernel._journal_payloads import journals
from domain_kernel.configuration import DocumentCopyPolicy, InferenceDestination
from domain_kernel.data_handling import (
    DataCategory,
    InferenceReport,
    LocalProcessingReport,
    RetentionRecord,
)
from domain_kernel.discovery.application.settings import endpoint_decision_settings
from domain_kernel.discovery.infrastructure import openai_decisions
from domain_kernel.discovery.infrastructure.gateway_options import GatewayOptions
from domain_kernel.discovery.infrastructure.host_managed_gateway import HostManagedGateway
from domain_kernel.discovery.infrastructure.langgraph_gateway import LangGraphDiscoveryGateway
from domain_kernel.discovery.infrastructure.litellm_gateway import LiteLLMGateway
from domain_kernel.discovery.infrastructure.local_replay_gateway import LocalReplayGateway
from domain_kernel.discovery.infrastructure.managed_gateway import ManagedInferenceGateway
from domain_kernel.limits import (
    LimitConstraint,
    LimitOrigin,
    LimitRecord,
    LimitState,
)

if TYPE_CHECKING:
    from domain_kernel._settings import RuntimeSettings
    from domain_kernel.configuration import ClientConfiguration
    from domain_kernel.limits import LimitReport
    from domain_kernel.sources.application.service import SourceRuntime


def _inventory(
    *,
    config: ClientConfiguration,
    gateway: object,
    kind: str,
    original_stores: tuple[str, ...],
    artifact_stores: tuple[str, ...],
) -> tuple[RetentionRecord, ...]:
    policy = config.retention
    database = (config.database.type,)
    stores = journals(gateway=gateway)
    request_locations = tuple(dict.fromkeys(store.name for store in stores))
    reply_locations = tuple(dict.fromkeys(store.name for store in stores if store.readable))
    checkpoints = (
        ("checkpoints/objects", "discovery audit JSON")
        if any(name.endswith(".sqlite3") for name in reply_locations) and policy.model_responses
        else ()
    )
    records: list[RetentionRecord] = []

    def add(
        category: DataCategory, disposition: str, locations: tuple[str, ...], explanation: str
    ) -> None:
        records.append(
            RetentionRecord(
                category=category,
                disposition=disposition,
                locations=locations,
                explanation=explanation,
            )
        )

    def optional(
        category: DataCategory, *, enabled: bool, locations: tuple[str, ...], explanation: str
    ) -> None:
        add(category, "permitted" if enabled else "off", locations if enabled else (), explanation)

    add(
        DataCategory.STATEMENT,
        "when_used",
        database,
        "Authored statements keep their text and attribution even under confidential retention.",
    )
    add(
        DataCategory.ORIGINAL,
        policy.document_copies.value,
        () if policy.document_copies is DocumentCopyPolicy.PROHIBITED else original_stores,
        {
            DocumentCopyPolicy.ON_REQUEST: "Only an explicit CopyTo stores an original.",
            DocumentCopyPolicy.PROHIBITED: "Copy requests are refused before reading the source.",
            DocumentCopyPolicy.AUTOMATIC: "Copy originals to the default store.",
        }[policy.document_copies]
        + " The upstream file remains under host control.",
    )
    optional(
        DataCategory.EXTRACTED_TEXT,
        enabled=policy.extracted_text,
        locations=database,
        explanation="Normalized captures can reconstruct source content.",
    )
    optional(
        DataCategory.EVIDENCE_EXCERPT,
        enabled=policy.evidence_excerpts,
        locations=database,
        explanation="Excerpts are independent of document copies.",
    )
    optional(
        DataCategory.DISCOVERY_GUIDANCE,
        enabled=policy.discovery_guidance,
        locations=database,
        explanation="Custom instructions and questions require durable attribution.",
    )
    optional(
        DataCategory.MODEL_REQUEST,
        enabled=policy.model_requests and bool(request_locations),
        locations=request_locations,
        explanation="Only an opted-in journal may keep request content. Headers are excluded.",
    )
    optional(
        DataCategory.MODEL_RESPONSE,
        enabled=policy.model_responses and bool(reply_locations),
        locations=reply_locations,
        explanation="Requires client and journal opt-in. Checkpoints may contain derived content.",
    )
    for category in (
        DataCategory.EVIDENCE_REFERENCE,
        DataCategory.QUOTATION,
        DataCategory.DEFINITION,
        DataCategory.REVIEW_DECISION,
        DataCategory.REFERENCE_DEFINITION,
        DataCategory.ONTOLOGY,
        DataCategory.PACK_DOCUMENTATION,
        DataCategory.NOTICE,
    ):
        add(
            category,
            "when_used",
            (*database, *checkpoints, "publication"),
            "Workflow, review and publication records can retain this content.",
        )
    add(
        DataCategory.EXECUTION_RECORD,
        "required",
        (
            *database,
            *request_locations,
            *checkpoints,
            *(
                (".domain-kernel/inference/dispatch.sqlite3",)
                if kind not in ("none", "unverified")
                else ()
            ),
        ),
        "Identifiers, attribution and fingerprints support recovery.",
    )
    add(
        DataCategory.LOG,
        "metadata",
        ("host logging",),
        "SDK diagnostic metadata excludes raw payloads.",
    )
    add(
        DataCategory.CACHE,
        "integration",
        ("integration cache",),
        "Inspect the selected parser and provider separately.",
    )
    add(
        DataCategory.EXPORT,
        "on_request",
        artifact_stores,
        "Exports can include approved evidence and definitions.",
    )
    add(
        DataCategory.BACKUP,
        "host",
        ("host backup",),
        "Backups can contain all historical data and need a host lifecycle.",
    )
    return tuple(records)


def _gateway_facts(
    gateway: object, /, *, prefix: str = "gateway"
) -> tuple[str, tuple[InferenceDestination, ...], tuple[LimitRecord, ...]]:
    limits: list[LimitRecord] = []
    routes: list[InferenceDestination] = []

    supplied = (
        supplied_options(gateway) if isinstance(gateway, GatewayOptions) else frozenset[str]()
    )

    def limit(name: str, value: float | None, unit: str, *, derived: bool = False) -> None:
        path = f"{prefix}.{name}"
        limits.append(
            LimitRecord(
                path=path,
                operation="generate",
                unit=unit,
                configured=value,
                origin=LimitOrigin.PYTHON if derived or name in supplied else LimitOrigin.DEFAULT,
                constraints=(
                    LimitConstraint(
                        path=path,
                        value=value,
                        state=LimitState.KNOWN if value is not None else LimitState.DISABLED,
                    ),
                ),
            )
        )

    if type(gateway) is LiteLLMGateway:
        limit("max_output_tokens", gateway.max_output_tokens, "tokens")
        kind = "LiteLLMGateway"
        routes.append(
            InferenceDestination(
                url=gateway.api_base.rstrip("/") + "/chat/completions", deployment=gateway.model
            )
        )
    elif type(gateway) is LocalReplayGateway or type(gateway) is LangGraphDiscoveryGateway:
        children: list[tuple[str, object]] = [("default", gateway.gateway)]
        if type(gateway) is LangGraphDiscoveryGateway:
            if gateway.decisions_active and gateway.decision_provider() is not None:
                routes.append(
                    InferenceDestination(
                        url=openai_decisions.URL, deployment=endpoint_decision_settings.MODEL
                    )
                )
            limit(
                "standalone_timeout",
                gateway.standalone_timeout,
                "seconds",
                derived=gateway.stage_timeout_seconds is not None,
            )
            limit("stage_timeout_seconds", gateway.stage_timeout_seconds, "seconds")
            limit("stage_max_attempts", gateway.stage_max_attempts, "attempts")
            limit("max_request_bytes", gateway.max_request_bytes, "bytes")
            limit("batch_bytes", gateway.batch_bytes, "bytes")
            limit("concurrency", gateway.concurrency, "calls")
            limit("endpoint_concurrency", gateway.endpoint_concurrency, "calls")
            children.extend(
                (stage.value, route.gateway) for stage, route in gateway.stage_routes.items()
            )
        elif type(gateway) is LocalReplayGateway:
            limit("max_attempts", gateway.max_attempts, "attempts")
        kinds: list[str] = []
        for stage, child in children:
            child_kind, targets, child_limits = _gateway_facts(child, prefix=f"{prefix}.{stage}")
            kinds.append(f"{stage}={child_kind}")
            routes.extend(targets)
            limits.extend(child_limits)
        return (
            f"{type(gateway).__name__} ({', '.join(kinds)})",
            tuple(routes),
            tuple(limits),
        )
    elif type(gateway) is ManagedInferenceGateway:
        routes.append(gateway.destination)
        kind = "ManagedInferenceGateway"
    elif type(gateway) is HostManagedGateway:
        kind = "host-managed"
        # A host property can execute arbitrary code. Only execution can evaluate it.
        path = f"{prefix}.stage_max_attempts"
        limits.append(
            LimitRecord(
                path=path,
                operation="discover",
                unit="attempts",
                configured=None,
                origin=LimitOrigin.HOST,
                constraints=(LimitConstraint(path=path, value=None, state=LimitState.UNKNOWN),),
            )
        )
    else:
        kind = "none" if gateway is None else "unverified"
    return kind, tuple(routes), tuple(limits)


def inspect_handling(
    *,
    settings: RuntimeSettings,
    gateway: object,
    parser_assets: tuple[str, ...],
    runtime: SourceRuntime,
    artifact_stores: tuple[str, ...],
) -> tuple[tuple[RetentionRecord, ...], InferenceReport, LocalProcessingReport, LimitReport]:
    """Describe possible locations and upper bounds without opening configured resources."""
    config = settings.configuration
    kind, routes, limits = _gateway_facts(gateway)
    policy = config.inference
    destinations = (*policy.authorized_remote_destinations, *policy.authorized_local_destinations)
    assets = list(parser_assets)
    if config.parsers.ontology:
        assets.append("RDFLib")
    return (
        _inventory(
            config=config,
            gateway=gateway,
            kind=kind,
            original_stores=tuple(runtime.stores),
            artifact_stores=artifact_stores,
        ),
        InferenceReport(
            gateway=kind,
            intended_routes=routes,
            permitted_destinations=tuple(
                d for d in destinations if d.url.startswith("https:") or policy.allow_loopback_http
            ),
            allow_loopback_http=policy.allow_loopback_http,
            offline=policy.offline,
            explanation=(
                "The host owns all transport and isolation after this explicit handoff."
                if kind == "host-managed"
                else "Grant current processing and transmission rights for the final payload."
                if runtime.data_authority is not None
                else "Configure a data authority before any managed handoff."
            ),
        ),
        LocalProcessingReport(
            required_assets=tuple(assets),
            explanation="Provision locally. No files or endpoints were opened.",
        ),
        configuration_limits(
            config=config,
            sources=runtime.source_limits,
            source=LimitOrigin.TOML
            if settings.configuration_source.value == "toml"
            else LimitOrigin.PYTHON,
            gateway_limits=limits,
        ),
    )
