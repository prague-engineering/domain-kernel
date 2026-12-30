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
        nullable = parser_clock or (
            prefix == "inference"
            and name
            in {
                "call_timeout_seconds",
                "stage_timeout_seconds",
                "run_timeout_seconds",
                "max_calls_per_run",
            }
        )
        if type(value) is not int and type(value) is not float and not (nullable and value is None):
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
        if prefix == "inference" and name in {
            "stage_timeout_seconds",
            "run_timeout_seconds",
            "max_calls_per_run",
            "max_concurrent_calls",
        }:
            operation = "discover"
        elif prefix == "inference":
            operation = "extract_proposals"
            constraints += (_HOST,)
            if name == "call_timeout_seconds":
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
    output, proposals = SchemaDiscoveryPolicy.consolidation_limits(
        explicit=explicit, output=policy.max_output_bytes, proposals=policy.max_proposals
    )
    report = LimitReport(records=tuple(records))
    for name, value, gateway_path in (
        ("max_output_bytes", output, None),
        ("max_request_bytes", policy.max_request_bytes, "gateway.max_request_bytes"),
        ("max_output_tokens", policy.max_output_tokens, "gateway.max_output_tokens"),
        ("max_proposals", proposals, None),
        (
            "max_attempts",
            policy.max_attempts
            if "max_attempts" in explicit
            else SchemaDiscoveryPolicy.DISCOVERY_STAGE_ATTEMPTS,
            "gateway.stage_max_attempts",
        ),
    ):
        original = report[f"inference.{name}"]
        path = f"discovery.{name}"
        constraints = (
            LimitConstraint(path=path, value=value),
            *(
                c
                for entry in gateway_limits
                if entry.path == gateway_path
                for c in entry.constraints
            ),
        )
        records.append(
            LimitRecord(
                path=path,
                operation="discover",
                unit=original.unit,
                configured=value,
                origin=original.origin,
                constraints=constraints,
            )
        )
    clock = report.call_timeout
    records.append(
        LimitRecord(
            path="discovery.call_timeout",
            operation="discover",
            unit="seconds",
            configured=clock.configured,
            origin=clock.origin,
            constraints=(
                clock.constraints[0],
                report.stage_timeout.constraints[0],
                report.run_timeout.constraints[0],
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
    return LimitReport(records=tuple(records))
