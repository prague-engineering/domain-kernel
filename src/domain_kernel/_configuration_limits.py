"""Build limit snapshots at configuration resolution, outside the detached value types."""

from __future__ import annotations

from typing import TYPE_CHECKING

from domain_kernel.discovery.domain.policies.schema_discovery_policy import SchemaDiscoveryPolicy
from domain_kernel.limits import (
    LimitConstraint,
    LimitOrigin,
    LimitRecord,
    LimitReport,
    LimitState,
    limit_unit,
)

if TYPE_CHECKING:
    from collections.abc import Iterator

    from domain_kernel.configuration import ClientConfiguration, ConfigurationModel


_HOST = LimitConstraint(path="host", value=None, state=LimitState.UNKNOWN)


def _settings(
    *,
    group: ConfigurationModel,
    prefix: str,
    source: LimitOrigin,
    gateway_limits: tuple[LimitRecord, ...] = (),
) -> Iterator[LimitRecord]:
    values = group.model_dump()
    for name in type(group).model_fields:
        value: object = values.get(name)
        parser_clock = prefix == "processing" and name == "parse_timeout_seconds"
        if (
            type(value) is not int
            and type(value) is not float
            and not (parser_clock and value is None)
        ):
            continue
        path = f"{prefix}.{name}"
        constraints = (
            LimitConstraint(
                path=path,
                value=value,
                state=LimitState.DISABLED if value is None else LimitState.KNOWN,
            ),
        )
        operation = "ingest_document" if parser_clock else "ingest_sources"
        if prefix == "inference":
            operation = "extract_proposals"
            constraints += (_HOST,)
            if name == "timeout_seconds":
                constraints += tuple(
                    c
                    for entry in gateway_limits
                    if entry.path == "gateway.standalone_timeout"
                    for c in entry.constraints
                )
        yield LimitRecord(
            path=path,
            operation=operation,
            unit=limit_unit(name),
            configured=value,
            origin=source if name in group.model_fields_set else LimitOrigin.DEFAULT,
            constraints=constraints,
        )


def source_limits(*, config: ClientConfiguration, source: LimitOrigin) -> LimitReport:
    """Capture source ceilings independently of gateway selection."""
    return LimitReport(
        records=(
            *_settings(group=config.processing, prefix="processing", source=source),
            *_settings(group=config.source_selection, prefix="source_selection", source=source),
        )
    )


def configuration_limits(
    *,
    config: ClientConfiguration,
    source: LimitOrigin,
    sources: LimitReport,
    gateway_limits: tuple[LimitRecord, ...],
) -> LimitReport:
    """Capture client settings, then add coordinated scopes without fabricating a run clock."""
    records = [
        *sources,
        *_settings(
            group=config.inference, prefix="inference", source=source, gateway_limits=gateway_limits
        ),
        *gateway_limits,
    ]
    policy = config.inference
    explicit = frozenset(policy.model_fields_set)
    budget, output, proposals = SchemaDiscoveryPolicy.consolidation_limits(
        explicit=explicit,
        timeout=policy.timeout_seconds,
        output=policy.max_output_bytes,
        proposals=policy.max_proposals,
    )
    for name, setting, value in (
        ("consolidation_timeout", "timeout_seconds", budget),
        ("max_output_bytes", "max_output_bytes", output),
        ("max_proposals", "max_proposals", proposals),
        ("max_attempts", "max_attempts", SchemaDiscoveryPolicy.DISCOVERY_STAGE_ATTEMPTS),
    ):
        original = next(item for item in records if item.path == f"inference.{setting}")
        path = f"discovery.{name}"
        constraints = (LimitConstraint(path=path, value=value),)
        if name == "max_attempts":
            if setting in explicit:
                constraints += original.constraints[:1]
            constraints += tuple(
                c
                for entry in gateway_limits
                if entry.path == "gateway.stage_max_attempts"
                for c in entry.constraints
            )
        records.append(
            LimitRecord(
                path=path,
                operation="discover",
                unit=original.unit,
                configured=original.configured,
                origin=original.origin,
                constraints=constraints,
            )
        )
    clock = next(item for item in records if item.path == "inference.timeout_seconds")
    records.append(
        LimitRecord(
            path="discovery.call_timeout",
            operation="discover",
            unit="seconds",
            configured=clock.configured,
            origin=clock.origin,
            constraints=(
                LimitConstraint(
                    path="discovery.remaining_consolidation",
                    value=budget,
                    state=LimitState.UPPER_BOUND,
                ),
                LimitConstraint(
                    path="discovery.handoff",
                    value=SchemaDiscoveryPolicy.DISCOVERY_STAGE_TIMEOUT_SECONDS,
                ),
                *(
                    c
                    for entry in gateway_limits
                    if entry.path == "gateway.stage_timeout_seconds"
                    for c in entry.constraints
                ),
                _HOST,
            ),
        )
    )
    records.extend(
        LimitRecord(
            path=path,
            operation="discover",
            unit="seconds",
            configured=None,
            origin=LimitOrigin.DEFAULT,
            constraints=(LimitConstraint(path=path, value=None, state=LimitState.INAPPLICABLE),),
        )
        for path in ("discovery.stage_timeout", "discovery.run_timeout")
    )
    return LimitReport(records=tuple(records))
