"""Evaluate the observed dependency closure without influencing the resolver."""

from __future__ import annotations

from collections import deque
from datetime import timedelta
from typing import TYPE_CHECKING, ClassVar

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name
from pydantic import BaseModel, ConfigDict

if TYPE_CHECKING:
    from collections.abc import Mapping
    from datetime import datetime


class Distribution(BaseModel):
    """Metadata read by the target interpreter before harness installation."""

    model_config: ClassVar[ConfigDict] = ConfigDict(frozen=True, extra="forbid")
    name: str
    version: str
    requires: tuple[str, ...]
    location: str
    extras: tuple[str, ...]


class DependencyPolicy:
    """Enforce package metadata and compare the selected target graph against the lock."""

    @staticmethod
    def eligible(*, uploaded_at: datetime | None, evaluated_at: datetime, role: str) -> bool:
        """Require a known release time and seven complete days for every dependency."""
        if role not in {"direct", "transitive", "build"}:
            raise ValueError("Unknown dependency role")
        return uploaded_at is not None and evaluated_at - uploaded_at >= timedelta(days=7)

    @staticmethod
    def closure(
        *,
        packages: Mapping[str, Distribution],
        extras: tuple[str, ...],
        environment: Mapping[str, str],
    ) -> set[str]:
        """Validate every active edge including nested extra requests. Return direct names."""
        pending = deque(("domain-kernel", extra) for extra in ("", *extras))
        visited: set[tuple[str, str]] = set()
        direct: set[str] = set()
        while pending:
            name, extra = pending.popleft()
            if (name, extra) in visited:
                continue
            visited.add((name, extra))
            if extra and extra not in packages[name].extras:
                msg = f"Undeclared extra {name}[{extra}]"
                raise ValueError(msg)
            for raw in packages[name].requires:
                req = Requirement(raw)
                if req.marker and not req.marker.evaluate(
                    environment={**environment, "extra": extra}
                ):
                    continue
                dep = canonicalize_name(req.name)
                if (
                    req.url
                    or dep not in packages
                    or not req.specifier.contains(packages[dep].version, prereleases=True)
                ):
                    msg = f"Unmet or non-registry requirement from {name}: {req}"
                    raise ValueError(msg)
                if name == "domain-kernel":
                    direct.add(dep)
                pending.extend((dep, e) for e in ("", *sorted(req.extras)))
        unexplained = packages.keys() - {name for name, _ in visited}
        if unexplained:
            msg = f"Unexpected installed distributions {sorted(unexplained)}"
            raise ValueError(msg)
        return direct

    @staticmethod
    def compare(
        *, packages: Mapping[str, Distribution], locked: str, environment: Mapping[str, str]
    ) -> dict[str, tuple[str | None, str | None]]:
        """Report permitted version and closure differences after constraint checking."""
        expected: dict[str, str] = {}
        for line in locked.splitlines():
            if not line or line.startswith("#"):
                continue
            req = Requirement(line)
            if not req.marker or req.marker.evaluate(environment=environment):
                (pin,) = req.specifier
                expected[canonicalize_name(req.name)] = pin.version
        actual = {name: dist.version for name, dist in packages.items() if name != "domain-kernel"}
        return {
            name: (expected.get(name), actual.get(name))
            for name in sorted(expected.keys() | actual.keys())
            if expected.get(name) != actual.get(name)
        }
