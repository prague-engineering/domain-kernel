"""Detached limit facts and side-effect-free resolution of public operation overrides."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING

from domain_kernel.discovery.domain.policies.schema_discovery_policy import SchemaDiscoveryPolicy

if TYPE_CHECKING:
    from collections.abc import Iterator

    from domain_kernel.configuration import ClientConfiguration, ConfigurationModel


class LimitState(StrEnum):
    """What can be established without measuring an execution."""

    KNOWN = "known"
    UPPER_BOUND = "upper_bound"
    UNKNOWN = "unknown"
    DISABLED = "disabled"
    INAPPLICABLE = "inapplicable"
    EXHAUSTED = "exhausted"


class LimitOrigin(StrEnum):
    """Where the configured value came from."""

    DEFAULT = "default"
    PYTHON = "python"
    TOML = "toml"
    OVERRIDE = "override"
    HOST = "host"


@dataclass(frozen=True, slots=True, kw_only=True)
class LimitConstraint:
    """One named independent constraint on the effective value."""

    path: str
    value: int | float | None
    state: LimitState = LimitState.KNOWN


@dataclass(frozen=True, slots=True, kw_only=True)
class LimitRecord:
    """A captured numeric limit and the parties that can affect it."""

    path: str
    operation: str
    unit: str
    configured: int | float | None
    origin: LimitOrigin
    constraints: tuple[LimitConstraint, ...]

    @property
    def effective(self) -> int | float | None:
        """Return the tightest known applicable ceiling."""
        return min((c.value for c in self.constraints if c.value is not None), default=None)

    @property
    def state(self) -> LimitState:
        """Avoid treating undisclosed limits as infinite."""
        if self.effective is None:
            if any(c.state is LimitState.UNKNOWN for c in self.constraints):
                return LimitState.UNKNOWN
            return self.constraints[0].state
        if any(c.state in {LimitState.UNKNOWN, LimitState.UPPER_BOUND} for c in self.constraints):
            return LimitState.UPPER_BOUND
        return LimitState.KNOWN

    @property
    def controlling(self) -> tuple[str, ...]:
        """Name every tied constraint."""
        if self.effective is None:
            return tuple(c.path for c in self.constraints if c.state is self.state)
        return tuple(c.path for c in self.constraints if c.value == self.effective)

    @property
    def next_action(self) -> str:
        """Return a safe response without implying a host allowance."""
        if self.state is LimitState.INAPPLICABLE:
            return "This operation does not enforce that deadline."
        if self.state is LimitState.DISABLED:
            return "No separate cap is set here. Check the other limits for this operation."
        if self.state in {LimitState.UNKNOWN, LimitState.UPPER_BOUND}:
            return "Confirm the gateway or host ceiling before increasing the SDK setting."
        return "Reduce the requested work or review the controlling settings."

    @property
    def explanation(self) -> str:
        """Describe only facts already present in the record."""
        facts = ", ".join(
            f"{c.path}={c.value if c.value is not None else c.state.value}"
            for c in self.constraints
        )
        value = self.effective if self.effective is not None else self.state.value
        return (
            f"{self.operation} uses {self.path} "
            f"({self.origin.value}, configured {self.configured}). "
            f"Effective {self.state.value} {value} {self.unit}. Constraints {facts}. "
            f"Controlled by {', '.join(self.controlling)}. {self.next_action}"
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class LimitReport:
    """Enumerate the captured facts by stable path or named clock."""

    records: tuple[LimitRecord, ...]

    def __iter__(self) -> Iterator[LimitRecord]:
        """Iterate in stable display order."""
        return iter(self.records)

    def __getitem__(self, path: str, /) -> LimitRecord:
        """Select one record by its setting or scope path."""
        for record in self.records:
            if record.path == path:
                return record
        raise KeyError(path)

    @property
    def call_timeout(self) -> LimitRecord:
        """Standalone model handoff."""
        return self["inference.timeout_seconds"]

    @property
    def consolidation_timeout(self) -> LimitRecord:
        """One compact discovery consolidation."""
        return self["discovery.consolidation_timeout"]

    @property
    def stage_timeout(self) -> LimitRecord:
        """Coordinated stage deadline, if present."""
        return self["discovery.stage_timeout"]

    @property
    def run_timeout(self) -> LimitRecord:
        """Total discovery deadline, if present."""
        return self["discovery.run_timeout"]

    @property
    def page_size(self) -> LimitRecord:
        """Number of items requested per page."""
        return self["page_size"]


_HOST = LimitConstraint(path="host", value=None, state=LimitState.UNKNOWN)


def limit_unit(name: str, /) -> str:
    """Identify the numeric unit independently of the configured amount."""
    if name.endswith("_ms"):
        return "milliseconds"
    if name.endswith("bytes") or name == "byte_limit":
        return "bytes"
    if name.endswith("seconds"):
        return "seconds"
    return "count"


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
        if type(value) is not int and type(value) is not float:
            continue
        path = f"{prefix}.{name}"
        constraints = (LimitConstraint(path=path, value=value),)
        if prefix == "inference":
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
            operation="extract_proposals" if prefix == "inference" else "ingest_sources",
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
    *, config: ClientConfiguration, source: LimitOrigin, gateway_limits: tuple[LimitRecord, ...]
) -> LimitReport:
    """Capture client settings, then add coordinated scopes without fabricating a run clock."""
    records = [
        *source_limits(config=config, source=source),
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
