"""Resolve per-operation overrides by exact SDK function identity."""

from dataclasses import replace
from types import FunctionType, MethodType

from domain_kernel.composition import compose_models, slice_model
from domain_kernel.discovery.api.evidence_reader import EvidenceReader
from domain_kernel.interchange import load_linkml
from domain_kernel.limits import (
    LimitConstraint,
    LimitOrigin,
    LimitRecord,
    LimitReport,
    LimitState,
    document_limits,
    limit_unit,
)
from domain_kernel.modeling.application.reasoning import reason_ontology
from domain_kernel.modeling.domain.portable.bundle import BUNDLE_MAX_BYTES, DomainModelBundle
from domain_kernel.ontologies import load_ontology, serialize_ontology, transcode_ontology
from domain_kernel.reference_packs.domain.packs import ReferencePack
from domain_kernel.shared.domain.policies.limit_policy import page_limit, scope_budget
from domain_kernel.shared.domain.value_objects.ontology_limits import OntologyLimits


def _operation_limit(
    *, operation: str, name: str, value: int, explicit: bool, ceiling: int | None = None
) -> LimitRecord:
    bounds = (LimitConstraint(path=name, value=value),)
    if ceiling is not None:
        bounds += (LimitConstraint(path=f"{operation}.maximum", value=ceiling),)
    return LimitRecord(
        path=name,
        operation=operation,
        unit=limit_unit(name),
        configured=value,
        origin=LimitOrigin.OVERRIDE if explicit else LimitOrigin.DEFAULT,
        constraints=bounds,
    )


def _independent_limits(
    *, name: str, options: dict[str, int | None], defaults: dict[str, int]
) -> LimitReport:
    if options.keys() - defaults.keys():
        raise TypeError("Select only supported limits for this operation")
    records: list[LimitRecord] = []
    for key, default in defaults.items():
        value = options.get(key, default)
        if type(value) is not int or value < (0 if key == "max_hops" else 1):
            msg = f"Check the configured {key} value"
            raise ValueError(msg)
        records.append(
            _operation_limit(operation=name, name=key, value=value, explicit=key in options)
        )
    return LimitReport(records=tuple(records))


def inspect_limits(*, operation: object, **options: int | OntologyLimits | None) -> LimitReport:
    """Resolve named public limits by exact method identity without executing user code."""
    from domain_kernel.project import Project  # noqa: PLC0415

    owner: object = operation.__self__ if type(operation) is MethodType else None
    function: object = operation.__func__ if type(operation) is MethodType else operation
    if type(function) is not FunctionType:
        raise TypeError("Select a supported public SDK operation")
    name = function.__name__
    if (
        any(
            function is f
            for f in (load_ontology, serialize_ontology, transcode_ontology, reason_ontology)
        )
        and owner is None
    ):
        return _ontology_limits(name=name, options=options)
    if any(type(n) is not int and n is not None for n in options.values()):
        raise TypeError("Supply only supported numeric options")
    numeric = {k: v for k, v in options.items() if type(v) is int or v is None}
    if function is EvidenceReader.page and type(owner) is EvidenceReader:
        size = numeric.get("byte_limit")
        if numeric.keys() != {"byte_limit"} or size is None:
            raise TypeError("Supply the evidence byte_limit")
        maximum = owner.limits.max_page_bytes
        selected = scope_budget(override=size, configured=maximum, field="Evidence page bytes")
        return LimitReport(
            records=(
                _operation_limit(
                    operation=name,
                    name="byte_limit",
                    value=selected,
                    explicit=True,
                    ceiling=maximum,
                ),
            )
        )
    if (
        owner is None
        and (function is compose_models or function is load_linkml or function is slice_model)
    ) or (owner is ReferencePack and function is ReferencePack.deserialize.__func__):
        defaults = {"max_bytes": 64 * 1024 * 1024}
        if function is slice_model:
            defaults.update(max_definitions=10_000, max_hops=0)
        return _independent_limits(name=name, options=numeric, defaults=defaults)
    if (
        type(owner) is Project
        and isinstance(owner, Project)
        and any(
            function is f
            for f in (
                Project.ingest_sources,
                Project.ingest_document,
                Project.ingest_document_revision,
                Project.ingest_documents,
                Project.get_evidence,
            )
        )
    ):
        return _source_limits(name=name, maxima=owner.source_limits, numeric=numeric)
    if function is DomainModelBundle.deserialize.__func__ and owner is DomainModelBundle:
        return _bundle_limits(name=name, options=numeric)
    return _bound_operation(function=function, owner=owner, name=name, numeric=numeric)


def _bound_operation(
    *, function: FunctionType, owner: object, name: str, numeric: dict[str, int | None]
) -> LimitReport:
    from domain_kernel.modeling.api.model import Model  # noqa: PLC0415

    if type(owner) is Model and any(
        function is f
        for f in (
            Model.discover,
            Model.resume_discovery,
            Model.continue_discovery,
            Model.extract_proposals,
        )
    ):
        if numeric:
            raise TypeError("Configure execution limits on the client before starting work.")
        return _inference(
            limits=owner.inference_limits, standalone=function is Model.extract_proposals
        )
    return _page(function=function, owner=owner, name=name, numeric=numeric)


def _inference(*, limits: LimitReport, standalone: bool) -> LimitReport:
    """Select the operation's captured constraints without reading any workspace state."""
    if standalone:
        return LimitReport(
            records=tuple(
                replace(
                    item,
                    operation="extract_proposals",
                    constraints=(
                        LimitConstraint(path=item.path, value=None, state=LimitState.INAPPLICABLE),
                    ),
                )
                if item.operation == "discover"
                else item
                for item in limits
                if not item.path.startswith("discovery.")
            )
        )
    return LimitReport(
        records=tuple(
            replace(
                item, operation="discover", constraints=limits["discovery.call_timeout"].constraints
            )
            if item.path == "inference.call_timeout_seconds"
            else item
            for item in limits
        )
    )


def _ontology_limits(*, name: str, options: dict[str, int | OntologyLimits | None]) -> LimitReport:
    supplied = options.get("limits")
    if options.keys() - {"limits"} or (
        supplied is not None and type(supplied) is not OntologyLimits
    ):
        raise TypeError("Supply the ontology limits for this operation")
    bounds = OntologyLimits() if supplied is None else supplied
    return LimitReport(
        records=tuple(
            _operation_limit(operation=name, name=key, value=v, explicit=supplied is not None)
            for key, v in (
                ("max_bytes", bounds.max_bytes),
                ("max_documents", bounds.max_documents),
                ("max_statements", bounds.max_statements),
                ("timeout_ms", bounds.timeout_ms),
            )
        )
    )


def _source_limits(
    *, name: str, maxima: LimitReport, numeric: dict[str, int | None]
) -> LimitReport:
    if numeric.keys() - {"max_files", "max_concurrent_sources"}:
        raise TypeError("Supply source selection limits only")
    if name != "ingest_sources":
        if name != "ingest_documents" and numeric:
            raise TypeError("Only a batch accepts document limits")
        return document_limits(
            limits=maxima,
            operation=name,
            max_files=numeric.get("max_files"),
            max_concurrent_sources=numeric.get("max_concurrent_sources"),
        )
    records: list[LimitRecord] = []
    for path in ("source_selection.max_files", "processing.max_concurrent_sources"):
        field = path.split(".")[-1]
        setting = maxima[path]
        maximum = setting.configured
        if type(maximum) is not int:
            raise TypeError("Inspect a configured source limit")
        requested = numeric.get(field)
        resolved = scope_budget(override=requested, configured=maximum, field=field)
        records.append(
            replace(
                setting,
                operation=name,
                path=field,
                configured=resolved,
                origin=setting.origin if requested is None else LimitOrigin.OVERRIDE,
                constraints=setting.constraints
                if requested is None
                else (LimitConstraint(path=field, value=resolved), *setting.constraints),
            )
        )
    return LimitReport(records=tuple(records))


def _page(
    *, function: FunctionType, owner: object, name: str, numeric: dict[str, int | None]
) -> LimitReport:
    from domain_kernel.client import Client  # noqa: PLC0415
    from domain_kernel.modeling.api.model import Model  # noqa: PLC0415
    from domain_kernel.project import Project  # noqa: PLC0415

    for cls, methods in (
        (DomainModelBundle, (DomainModelBundle.list_relationships,)),
        (Client, (Client.list_projects, Client.list_reference_packs)),
        (
            Project,
            (
                Project.list_models,
                Project.list_source_revisions,
                Project.list_sources,
                Project.get_audit_history,
            ),
        ),
        (
            Model,
            (
                Model.get_audit_history,
                Model.list_publications,
                Model.list_versions,
                Model.list_discovery_runs,
                Model.get_review_history,
                Model.list_review_cases,
                Model.iter_review_cases,
                Model.list_definitions,
                Model.get_definition_history,
            ),
        ),
    ):
        if (owner is None or type(owner) is cls) and any(function is method for method in methods):
            key = "page_size" if function is Model.iter_review_cases else "limit"
            if numeric.keys() - {key}:
                msg = f"Supply only {key} for this operation"
                raise TypeError(msg)
            value = numeric.get(key, 50)
            if value is None:
                raise ValueError("Use a positive page size")
            maximum = 100 if function is Model.list_discovery_runs else None
            return LimitReport(
                records=(
                    _operation_limit(
                        operation=name,
                        name="page_size",
                        value=page_limit(value=value, maximum=maximum),
                        explicit=bool(numeric),
                        ceiling=maximum,
                    ),
                )
            )
    raise TypeError("Select a supported public SDK operation")


def _bundle_limits(*, name: str, options: dict[str, int | None]) -> LimitReport:
    if options.keys() - {"max_bytes"}:
        raise TypeError("Supply max_bytes only")
    size = options.get("max_bytes", BUNDLE_MAX_BYTES)
    if size is None or type(size) is not int or size < 1:
        raise ValueError("Choose a positive bundle byte limit")
    return LimitReport(
        records=(
            _operation_limit(
                operation=name,
                name="max_bytes",
                value=size,
                explicit=bool(options),
                ceiling=BUNDLE_MAX_BYTES,
            ),
        )
    )
