"""Execute D1 with a dedicated environment, cache, database namespace and report per row."""

from __future__ import annotations

import hashlib
import platform
import shutil
import subprocess
import sys
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING

from development.consumer_install.audit import AdvisoryAudit
from development.consumer_install.harness import Harness
from development.consumer_install.installer import IndependentInstaller
from development.consumer_install.inventory import Inventory, ResolverLog
from development.consumer_install.pillow import PillowException
from development.consumer_install.report import RowResult, check_evidence, required, save

if TYPE_CHECKING:
    from development.consumer_install.matrix import InstallationRow

_FAILURES = (ValueError, RuntimeError, OSError, subprocess.SubprocessError)


@dataclass(frozen=True, slots=True, kw_only=True)
class Candidate:
    """One build shared by every row."""

    wheel: Path
    source: Path
    digests: dict[str, str]
    revision: str


@dataclass(frozen=True, slots=True, kw_only=True)
class _Attempt:
    row: InstallationRow
    output: Path
    artifact: Path
    result: RowResult
    installer: IndependentInstaller

    def _failure(self, check: str, error: Exception) -> None:
        self.result.checks[check] = "BLOCKED" if isinstance(error, OSError) else "FAILED"
        _ = sys.stderr.write(f"{self.row.name} {check}: {error}\n")

    def policy(self, inventory: Inventory, clock: datetime) -> None:
        """Keep advisory and age observations independent of consumer success."""
        direct, diff = inventory.compare(row=self.row)
        save(self.output / "lock-diff.json", diff)
        self.result.checks["lock"] = "PASSED"
        log = (self.output / "resolver.log").read_text()
        selections = ResolverLog.selections(
            log=log, runtime={k: v.version for k, v in inventory.indexed.items()}, direct=direct
        )
        builtin = "Performing direct build for domain-kernel @" in log
        builds = [s.model_dump() for s in selections if s.role == "build"]
        save(self.output / "build.json", {"sdk_builtin_uv_backend": builtin, "registry": builds})
        if self.row.source and not builtin and not builds:
            raise ValueError("No sdist build evidence")
        self.result.checks["build"] = "PASSED"
        try:
            files = AdvisoryAudit.registry(selections)
            save(self.output / "registry.json", [f.model_dump(mode="json") for f in files])
            ages = AdvisoryAudit.ages(selections=selections, files=files, clock=clock)
            save(self.output / "ages.json", {"evaluated_at": clock.isoformat(), "files": ages})
            self.result.checks["age"] = (
                "PASSED" if all(item["eligible"] for item in ages) else "FAILED"
            )
        except _FAILURES as error:
            self._failure("age", error)
        findings = AdvisoryAudit.check(selections=selections)
        now = datetime.now(UTC)
        record = {"queried_at": now.isoformat(), "osv": findings}
        save(self.output / "audit.json", record)
        if any(findings.values()):
            self.result.checks["advisories"] = "FAILED"
            exception = PillowException.assess(
                selections=selections,
                findings=findings,
                profile=self.row.name,
                revision=self.result.revision,
                now=now,
            )
            if exception is None:
                return
            save(
                self.output / "audit.json",
                {**record, "exception": exception.model_dump(mode="json")},
            )
            _ = sys.stderr.write(
                f"{self.row.name}: {exception.advisory} until {exception.expires}; "
                "Pillow needs a bump\n"
            )
        self.result.checks["advisories"] = "PASSED"

    def consumers(self, inventory: Inventory) -> None:
        """Always retain evidence of attempted imports and network access."""
        harness = Harness(installer=self.installer, inventory=inventory)
        try:
            harness.pristine(row=self.row, output=self.output, checks=self.result.checks)
            if self.row.tests:
                harness.regressions(
                    row=self.row,
                    artifact=self.artifact,
                    output=self.output,
                    revision=self.result.revision,
                )
                self.result.checks["regressions"] = "PASSED"
            self.result.checks["isolation"] = "PASSED"
        finally:
            if harness.events.exists():
                _ = shutil.copyfile(harness.events, self.output / "isolation.txt")

    def execute(self) -> None:
        """Capture a pristine inventory before adding anything to the target environment."""
        clock = datetime.now(UTC)
        _ = self.installer.install_row(
            row=self.row,
            artifact=self.artifact,
            digest=self.result.digests[self.artifact.name],
            output=self.output,
        )
        self.result.checks["installation"] = "PASSED"
        inventory = Inventory.capture(installer=self.installer, artifact=self.artifact)
        save(self.output / "inventory.json", inventory.model_dump(mode="json"))
        self.result.checks["metadata"] = "PASSED"
        self.result.checks["runtime"] = "PASSED"
        try:
            self.consumers(inventory)
        except _FAILURES as error:
            self._failure("consumer", error)
        try:
            self.policy(inventory, clock)
        except _FAILURES as error:
            self._failure("policy", error)


def run(*, row: InstallationRow, python: str, candidate: Candidate, output: Path) -> bool:
    """Record each attempt in a new directory without mutating earlier evidence."""
    output.mkdir(parents=True, exist_ok=False)
    artifact = candidate.source if row.source else candidate.wheel
    result = RowResult(
        revision=candidate.revision,
        python=python,
        profile=row.name,
        extras=row.extras,
        artifact=artifact.name,
        digests=candidate.digests,
        system=platform.system(),
        resolver="",
        checks=dict.fromkeys(required(row), "NOT_RUN"),
        evidence={},
    )
    try:
        with TemporaryDirectory(prefix="dk-consumer-") as work:
            installer = IndependentInstaller(workspace=Path(work), python=python)
            result.resolver = installer.run(installer.uv, "--version").strip().split(" (")[0]
            attempt = _Attempt(
                row=row, output=output, artifact=artifact, result=result, installer=installer
            )
            try:
                attempt.execute()
            finally:
                save(output / "commands.json", installer.recorded_commands())
    except _FAILURES as error:
        check = "metadata" if result.checks["installation"] == "PASSED" else "installation"
        result.checks[check] = "BLOCKED" if isinstance(error, OSError) else "FAILED"
        _ = sys.stderr.write(f"{row.name} {check}: {error}\n")
    for path in output.iterdir():
        if path.is_file():
            result.evidence[path.name] = hashlib.sha256(path.read_bytes()).hexdigest()
    path = output / "result.json"
    if set(result.checks.values()) == {"PASSED"}:
        try:
            check_evidence(path=path, row=row, result=result)
        except _FAILURES as error:
            result.checks["evidence"] = "BLOCKED" if isinstance(error, OSError) else "FAILED"
            _ = sys.stderr.write(f"{row.name} evidence: {error}\n")
    save(path, result.model_dump())
    return set(result.checks.values()) == {"PASSED"}
