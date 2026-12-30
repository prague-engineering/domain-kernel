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
    used: int | float | None = None
    remaining: int | float | None = None

    @property
    def effective(self) -> int | float | None:
        """Return the tightest known applicable ceiling."""
        return min((c.value for c in self.constraints if c.value is not None), default=None)

    @property
    def state(self) -> LimitState:
        """Avoid treating undisclosed limits as infinite."""
        if self.remaining == 0:
            return LimitState.EXHAUSTED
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
        if self.state is LimitState.EXHAUSTED:
            return "Start fresh authorized work. This allowance is exhausted."
        if any(name.startswith("gateway.") for name in self.controlling):
            return "Check the controlling gateway limit with its operator."
        if self.state is LimitState.DISABLED:
            return (
                "No call limit. Check time and retry limits before proceeding."
                if self.path.endswith("max_calls_per_run")
                else "No separate cap is set here. Check the other limits for this operation."
            )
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
        progress = "" if self.used is None else f" Used {self.used}."
        if self.remaining is not None:
            progress += f" Remaining {self.remaining}."
        return (
            f"{self.operation} uses {self.path} "
            f"({self.origin.value}, configured {self.configured}). "
            f"Effective {self.state.value} {value} {self.unit}. Constraints {facts}.{progress} "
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
        return self["inference.call_timeout_seconds"]

    @property
    def stage_timeout(self) -> LimitRecord:
        """Coordinated stage deadline, if present."""
        return self["inference.stage_timeout_seconds"]

    @property
    def run_timeout(self) -> LimitRecord:
        """Total discovery deadline, if present."""
        return self["inference.run_timeout_seconds"]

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
        if (
            type(value) is not int
            and type(value) is not float
            and not (
                prefix == "inference"
                and value is None
                and name
                in {
                    "call_timeout_seconds",
                    "stage_timeout_seconds",
                    "run_timeout_seconds",
                    "max_calls_per_run",
                }
            )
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
        if prefix == "inference" and name not in {
            "stage_timeout_seconds",
            "run_timeout_seconds",
            "max_calls_per_run",
            "max_concurrent_calls",
        }:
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
            operation="discover"
            if name
            in {
                "stage_timeout_seconds",
                "run_timeout_seconds",
                "max_calls_per_run",
                "max_concurrent_calls",
            }
            else "extract_proposals"
            if prefix == "inference"
            else "ingest_sources",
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
