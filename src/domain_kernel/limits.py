"""Detached limit facts and side-effect-free resolution of public operation overrides."""

from __future__ import annotations

from dataclasses import dataclass, replace
from enum import StrEnum
from typing import TYPE_CHECKING

from domain_kernel.shared.domain.policies.limit_policy import scope_budget

if TYPE_CHECKING:
    from collections.abc import Iterator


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
    FORMAT = "format"
    PARSER = "parser"
    READER = "reader"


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
        return self._known_remedy()

    def _known_remedy(self) -> str:
        if self.path == "processing.parse_timeout_seconds" and self.effective is not None:
            return self._parser_remedy()
        if self.path == "processing.max_pages":
            return "Select fewer Excel worksheets or keep physical pages within the limit."
        if self.origin is LimitOrigin.READER:
            return "Reduce reader metadata by narrowing the folder or selecting a file directly."
        if self.path == "source_selection.listing_timeout_seconds":
            return "Select a smaller folder or increase source_selection.listing_timeout_seconds."
        if any(path.startswith(("format.", "parser.")) for path in self.controlling):
            return (
                "Reduce the input to fit the format or parser ceiling before changing SDK settings."
            )
        return "Reduce the requested work or review the controlling settings."

    def _parser_remedy(self) -> str:
        others = tuple(path for path in self.controlling if path != self.path)
        if others:
            remedy = f"Reduce the input or change {', '.join(others)} first."
            if self.path in self.controlling:
                return f"{remedy} Disabling the SDK timer leaves the external limit in place."
            return remedy
        if type(self.configured) is not int:
            return "Inspect the controlling parser limit."
        larger = self.configured * 2
        external = [
            c.value for c in self.constraints if c.path != self.path and type(c.value) is int
        ]
        if external:
            larger = min(larger, *external)
        return (
            f"Increase processing.parse_timeout_seconds to {larger} or set "
            "parse_timeout_seconds=None in Python to disable the SDK parsing timeout."
        )

    @property
    def explanation(self) -> str:
        """Describe only facts already present in the record."""
        facts = ", ".join(
            f"{c.path}={c.value if c.value is not None else c.state.value}"
            for c in self.constraints
        )
        effective = (
            f"{self.state.value} {self.effective} {self.unit}"
            if self.effective is not None
            else f"{self.state.value} (unit {self.unit})"
        )
        verb = "reports" if self.state is LimitState.INAPPLICABLE else "uses"
        progress = "" if self.used is None else f" Used {self.used}."
        if self.remaining is not None:
            progress += f" Remaining {self.remaining}."
        return (
            f"{self.operation} {verb} {self.path} "
            f"({self.origin.value}, configured {self.configured}). "
            f"Effective {effective}. Constraints {facts}.{progress} "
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


def limit_unit(name: str, /) -> str:
    """Identify the numeric unit independently of the configured amount."""
    if name.endswith("_ms"):
        return "milliseconds"
    if name.endswith("bytes") or name == "byte_limit":
        return "bytes"
    if name.endswith("seconds"):
        return "seconds"
    return "count"


def document_limits(
    *,
    limits: LimitReport,
    operation: str,
    max_files: int | None = None,
    max_concurrent_sources: int | None = None,
) -> LimitReport:
    """Bind the applicable configuration and any narrower dispatch ceilings."""
    overrides = {
        "source_selection.max_files": max_files,
        "processing.max_concurrent_sources": max_concurrent_sources,
    }
    records: list[LimitRecord] = []
    for setting in limits:
        if operation != "ingest_documents" and setting.path.startswith("source_selection."):
            continue
        selected = replace(setting, operation=operation)
        override = overrides.get(setting.path)
        if override is not None:
            if type(setting.configured) is not int:
                raise TypeError("Inspect a configured source limit")
            field = setting.path.split(".")[-1]
            resolved = scope_budget(override=override, configured=setting.configured, field=field)
            selected = replace(
                selected,
                configured=resolved,
                origin=LimitOrigin.OVERRIDE,
                constraints=(LimitConstraint(path=field, value=resolved), *setting.constraints),
            )
        records.append(selected)
    return LimitReport(records=tuple(records))
