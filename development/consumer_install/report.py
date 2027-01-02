"""Require independent observations from every expected row on one candidate."""

from __future__ import annotations

import hashlib
import json
import subprocess
import xml.etree.ElementTree as ET
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel, Field, TypeAdapter

from development.consumer_install import pillow
from development.consumer_install.audit import RegistryFile
from development.consumer_install.installation_evidence import check_installation
from development.consumer_install.inventory import Inventory, ResolverLog, Selection
from development.consumer_install.matrix import PYTHONS, ROOT, UV_VERSION, ConsumerMatrix
from development.consumer_install.measurements import verify_measurements
from development.consumer_install.policy import DependencyPolicy
from development.consumer_install.scenarios import check_controls, installed_cases, require_exact

if TYPE_CHECKING:
    from development.consumer_install.matrix import InstallationRow

type Verdict = Literal["PASSED", "FAILED", "BLOCKED", "NOT_RUN", "NOT_APPLICABLE"]


def revision() -> str:
    """Identify both the Git base and any local changes to the candidate inputs."""
    head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()  # noqa: S607 - fixed local Git query
    paths = subprocess.check_output(
        ["git", "ls-files", "-z", "--modified", "--others", "--exclude-standard"],  # noqa: S607 - fixed local Git query
        cwd=ROOT,
    )
    delta = subprocess.check_output(["git", "diff", "--binary", "HEAD"], cwd=ROOT)  # noqa: S607 - fixed local Git query
    if not paths and not delta:
        return head
    digest = hashlib.sha256(delta)
    for name in sorted(p for p in paths.split(b"\0") if p):
        path = ROOT / name.decode()
        digest.update(name)
        if path.is_file() and not path.is_symlink():
            digest.update(hashlib.sha256(path.read_bytes()).digest())
    return f"{head}+{digest.hexdigest()}"


def save(path: Path, value: object) -> None:
    """Publish one complete, stable JSON observation."""
    data = json.dumps(value, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    pending = path.with_suffix(".pending")
    _ = pending.write_text(data, encoding="utf-8")
    _ = pending.replace(path)


def required(row: InstallationRow) -> set[str]:
    """Specify the observations a row must supply independently of actual output."""
    names = {
        "installation",
        "metadata",
        "origins",
        "runtime",
        "build",
        "lock",
        "age",
        "advisories",
        "isolation",
    }
    if installed_cases(row):
        names.update(("regressions", "pristine"))
    if not row.extras:
        names.update(("quickstart", "portable"))
    if "documents" in row.extras:
        names.update(
            x for x in ("documents-specialty", "documents-media", "inference") if x in row.extras
        )
    return names


class RowResult(BaseModel):
    """Report one installation attempt. Partial runs cannot qualify the matrix."""

    revision: str
    python: str
    profile: str
    extras: tuple[str, ...]
    artifact: str
    digests: dict[str, str]
    system: str
    resolver: str
    checks: dict[str, Verdict]
    evidence: dict[str, str]

    def verify(
        self, *, row: InstallationRow, python: str, source: str, digests: dict[str, str]
    ) -> None:
        """Reject foreign, incomplete, drifted or non-Linux results."""
        expected = next(
            name for name in digests if name.endswith(".tar.gz" if row.source else ".whl")
        )
        if self.system != "Linux":
            msg = f"Linux qualification requires Linux reports. Received {self.system}."
            raise ValueError(msg)
        if self.resolver != f"uv {UV_VERSION}":
            msg = f"Repeat the installation with uv {UV_VERSION}"
            raise ValueError(msg)
        if self.revision != source or self.digests != digests:
            raise ValueError("Mismatched build identity. Use the same revision and artifact pair.")
        if (self.profile, self.python, self.extras, self.artifact) != (
            row.name,
            python,
            row.extras,
            expected,
        ):
            raise ValueError(
                "Mismatched installation identity. Check the selection and interpreter."
            )
        invalid = required(row) ^ self.checks.keys()
        invalid.update(name for name, value in self.checks.items() if value != "PASSED")
        if invalid:
            msg = f"Missing or unsuccessful mandatory observation {sorted(invalid)}"
            raise ValueError(msg)


class _Builds(BaseModel):
    sdk_builtin_uv_backend: bool
    registry: tuple[Selection, ...]


class _FileDate(Selection):
    registry_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    eligible: Literal[True]
    early: bool
    uploaded: datetime


class _Dates(BaseModel):
    evaluated_at: datetime
    files: tuple[_FileDate, ...]


class _Audit(BaseModel, extra="forbid"):
    queried_at: datetime
    osv: dict[str, list[str]]


def _check_audit(
    directory: Path, *, row: InstallationRow, result: RowResult, inventory: Inventory
) -> None:
    """A green summary cannot overrule missing, too-new or vulnerable dependencies."""
    builds = _Builds.model_validate_json((directory / "build.json").read_bytes())
    dates = _Dates.model_validate_json((directory / "ages.json").read_bytes())
    registry = TypeAdapter(list[RegistryFile]).validate_json(
        (directory / "registry.json").read_bytes()
    )
    if len(registry) != len(dates.files) or any(
        remote.filename != item.filename
        or remote.digests.get("sha256") != item.registry_sha256
        or remote.upload_time_iso_8601 != item.uploaded
        for remote, item in zip(registry, dates.files, strict=True)
    ):
        raise ValueError("Registry file evidence mismatch")
    audit = _Audit.model_validate_json((directory / "audit.json").read_bytes())
    log = (directory / "resolver.log").read_text()
    ResolverLog.verify_install(
        log=log,
        inventory=inventory,
        row=row,
        artifact=result.artifact,
        interval=(dates.evaluated_at, audit.queried_at),
    )
    selections = ResolverLog.selections(
        log=log,
        runtime={k: dist.version for k, dist in inventory.indexed.items()},
        direct=inventory.direct(extras=result.extras),
    )
    builtin = "Performing direct build for domain-kernel @" in log
    if (
        builds.sdk_builtin_uv_backend != builtin
        or (result.artifact.endswith(".tar.gz") and not builtin and not builds.registry)
        or tuple(s for s in selections if s.role == "build") != builds.registry
    ):
        raise ValueError("Incomplete build record")
    expected = {(s.name, s.version, s.filename, s.role) for s in selections}
    observed = {(s.name, s.version, s.filename, s.role) for s in dates.files}
    if (
        not expected
        or len(dates.files) != len(expected)
        or observed != expected
        or audit.osv.keys() != {f"{s.name}=={s.version}" for s in selections}
    ):
        raise ValueError("Incomplete dependency evidence")
    if any(audit.osv.values()):
        raise ValueError("Unresolved dependency finding")
    runtime = [s.version for s in selections if s.name == "pillow" and s.role != "build"]
    if runtime != (["13.1.0"] if row.name in pillow.PROFILES else []):
        raise ValueError("Unexpected Pillow installation")
    now = datetime.now(UTC)
    if audit.queried_at > now:
        raise ValueError("Future audit evidence")
    for s, remote in zip(dates.files, registry, strict=True):
        ordinary = DependencyPolicy.eligible(
            uploaded_at=s.uploaded, evaluated_at=dates.evaluated_at, role=s.role
        )
        if s.name == "pillow" and s.version == "13.1.0" and not remote.verified(selection=s):
            raise ValueError("Unverified Pillow artifact")
        if s.early == ordinary or (
            not ordinary
            and not remote.authorized(
                profile=row.name, selection=s, evaluated=dates.evaluated_at, now=now
            )
        ):
            raise ValueError("Dependency age violation")


def reconcile(*, reports: Path, digests: dict[str, str], source: str) -> None:
    """Require exactly one intact installation record for each of the 34 Linux rows."""
    expected = {(py, row.name): row for py in PYTHONS for row in ConsumerMatrix.rows()}
    for path in reports.rglob("result.json"):
        result = RowResult.model_validate_json(path.read_bytes())
        identity = (result.python, result.profile)
        if identity not in expected:
            raise ValueError("Duplicate or unknown installation result")
        row = expected.pop(identity)
        try:
            result.verify(row=row, python=result.python, source=source, digests=digests)
        except ValueError as error:
            msg = f"{result.python} {row.name}: {error}"
            raise ValueError(msg) from error
        check_evidence(path=path, row=row, result=result)
    if expected:
        msg = f"Missing mandatory installation results {sorted(expected)}"
        raise ValueError(msg)

    check_controls(reports=reports, source=source)


def _verify_suite(*, path: Path, result: RowResult, inventory: Inventory) -> None:
    """Compare detached pytest provenance with the selected installation before credit."""
    root = ET.parse(path).getroot()  # noqa: S314 - local pytest report
    if root.tag == "testsuites" and len(root) == 1:
        root = root[0]
    expected = {
        "dk.python": inventory.python,
        "dk.install": str(inventory.site),
        "dk.profile": result.profile,
        "dk.revision": result.revision,
        "dk.wheel": result.digests[result.artifact],
    }
    if root.tag != "testsuite" or any(
        [p.get("value") for p in root.findall(f"./properties/property[@name='{name}']")] != [value]
        for name, value in expected.items()
    ):
        raise ValueError("Mismatched installed test suite identity")


def check_evidence(*, path: Path, row: InstallationRow, result: RowResult) -> None:
    """Reconcile the raw measurements both on production and on independent review."""
    if result.resolver != f"uv {UV_VERSION}":
        msg = f"Repeat the installation with uv {UV_VERSION}"
        raise ValueError(msg)
    files = evidence_files(row)
    if not files.issubset(result.evidence):
        raise ValueError("Missing mandatory evidence")
    for name, digest in result.evidence.items():
        entry = path.parent / name
        if (
            Path(name).name != name
            or entry.is_symlink()
            or hashlib.sha256(entry.read_bytes()).hexdigest() != digest
        ):
            raise ValueError("Evidence digest mismatch")
    _check_documents(path.parent, row=row)
    inventory = Inventory.model_validate_json((path.parent / "inventory.json").read_bytes())
    inventory.verify_target(python=result.python, system=result.system, artifact=result.artifact)
    check_installation(path.parent, inventory=inventory, row=row, artifact=result.artifact)
    if row.tests:
        if json.loads((path.parent / "pristine.json").read_bytes()) != [
            e for e in row.extras if not e.startswith("documents-")
        ]:
            raise ValueError("Incomplete pristine journey evidence")
        _verify_suite(path=path.parent / "cases.xml", result=result, inventory=inventory)
        observed = parse_cases(path=path.parent / "cases.xml", row=row)
        if json.loads((path.parent / "cases.json").read_bytes()) != observed:
            raise ValueError("Incomplete scenario report")
    _check_audit(path.parent, row=row, result=result, inventory=inventory)


def _check_documents(folder: Path, *, row: InstallationRow) -> None:
    if "documents" not in row.extras:
        return
    probes = {
        "specialty": (
            "Refused missing documents-specialty",
            "Reopened synthetic ODT evidence with odfdo",
        ),
        "media": (
            "Refused missing Whisper checkpoint",
            "Refused missing ffmpeg",
            "Decoded [16000] samples and reopened scripted transcript evidence",
        ),
    }
    for extension, markers in probes.items():
        if "documents-" + extension in row.extras:
            output = (folder / f"{extension}.txt").read_text()
            if output.splitlines().count(markers[-1]) != 1 or any(
                marker not in output for marker in markers[:-1]
            ):
                raise ValueError("Incomplete document observations: " + extension)


def evidence_files(row: InstallationRow) -> set[str]:
    """Require raw observations separately from summary verdicts."""
    files = {
        "resolver.log",
        "commands.json",
        "freeze.txt",
        "check.txt",
        "inventory.json",
        "origins.json",
        "ages.json",
        "registry.json",
        "audit.json",
        "lock-diff.json",
        "build.json",
        "isolation.txt",
    }
    if row.tests:
        files.update(("cases.xml", "cases.json", "pristine.json", "harness.json"))
    for ext in ("specialty", "media"):
        if "documents" in row.extras and "documents-" + ext in row.extras:
            files.add(ext + ".txt")
    if not row.extras:
        files.add("quickstart.txt")
    return files


_SQLITE_EXCLUSIONS = {
    "SQLite holds a read lock until this transaction ends",
    "Test the PostgreSQL workspace version",
    "Test the PostgreSQL pool binding",
}


_RESTORED = ("restored-offline", "restored-connected")


def observations(case: str) -> tuple[str, ...]:
    """Subcases inside a single pytest outcome need their own success markers."""
    match case.partition("[")[0]:
        case "test_completed_in_fresh_processes":
            return ("offline", "connected")
        case (
            "test_journal_and_transposed_pointer"
            | "test_lookup_refusal_and_restoration"
            | "test_request_identity"
            | "test_changed_request"
        ):
            return _RESTORED
        case "test_routing":
            ordinary = ("ordinary",) if case.endswith("[stage-only]") else ()
            return ("capture", "match", "context", "profile", *ordinary, *_RESTORED)
        case "test_offline_decisions":
            return ("capture", "table", "aliases", "active", "disabled", "restored", *_RESTORED)
        case "test_predictor_recovery_and_resumption":
            return (
                "completed",
                "profile",
                "label",
                "order",
                "restored",
                "intermediate",
                "ordinary",
                *_RESTORED,
            )
        case _:
            return ()


def _properties(test: ET.Element, *, name: str) -> dict[str, str]:
    case = test.attrib["name"]
    results: dict[str, str] = {}
    measured: list[tuple[str, str]] = []
    for prop in test.findall("properties/property"):
        key = prop.attrib["name"]
        value = prop.attrib["value"]
        if key.startswith("observed."):
            if value != "PASSED" or name + "." + key in results:
                raise ValueError("Invalid scenario observation")
            results[name + "." + key] = value
        if key.startswith("measured."):
            field = key.removeprefix("measured.")
            measured.append((field, value))
    verify_measurements(case=case, actual=measured)
    if results.keys() != {name + ".observed." + key for key in observations(case)}:
        raise ValueError("Missing discovery observation: " + case)
    return results


def parse_cases(*, path: Path, row: InstallationRow) -> dict[str, str]:
    """Check raw pytest identities before normalizing observations."""
    suite = ET.parse(path)  # noqa: S314 - local pytest output only
    tests = list(suite.iter("testcase"))
    names = tuple(t.attrib["classname"] + "." + t.attrib["name"] for t in tests)
    require_exact(expected={m + "." + case for m, case in installed_cases(row)}, observed=names)
    results: dict[str, str] = {}
    for test, name in zip(tests, names, strict=True):
        skip = test.find("skipped")
        if skip is not None and not (
            "test_postgresql" in name
            and "[sqlite" in name
            and skip.get("message") in _SQLITE_EXCLUSIONS
            and "test_sessions_are_isolated" not in name
        ):
            raise ValueError("Required integration case skipped: " + name)
        if test.find("error") is not None or test.find("failure") is not None:
            raise ValueError("Failed case: " + name)
        results[name] = "PASSED" if skip is None else "NOT_APPLICABLE"
        results.update(_properties(test, name=name))
    return results
