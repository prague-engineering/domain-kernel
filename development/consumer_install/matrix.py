"""Specify the reviewed D1 matrix independently of the artifact under test."""

from __future__ import annotations

import hashlib
import subprocess
import tarfile
import tomllib
from collections import Counter
from dataclasses import dataclass
from email.parser import BytesParser
from functools import cache
from pathlib import Path
from typing import TYPE_CHECKING, Final
from zipfile import ZipFile

from packaging.markers import Marker
from packaging.requirements import Requirement
from pydantic import BaseModel, Field

from development.package_profiles import CHECKS

if TYPE_CHECKING:
    from collections.abc import Iterable

ROOT: Final = Path(__file__).resolve().parents[2]
UV_VERSION: Final = "0.14.0"
PYTHONS: Final = ("3.13", "3.14")
EXTRAS: Final = (
    "documents",
    "documents-specialty",
    "documents-media",
    "inference",
    "linkml",
    "matching",
    "ontology",
    "postgres",
    "s3",
    "sharepoint",
    "discovery-workflow",
)


@dataclass(frozen=True, slots=True, kw_only=True)
class InstallationRow:
    """One exact artifact selection, without locked-profile prerequisites."""

    name: str
    extras: tuple[str, ...] = ()
    source: bool = False

    @property
    def tests(self) -> tuple[str, ...]:
        """Select applicable integration cases after pristine consumer observations."""
        if self.extras in (("documents-specialty",), ("documents-media",)):
            return ()
        cases = dict.fromkeys(test for extra in self.extras for test in CHECKS[extra].tests)
        if "discovery-workflow" in self.extras:
            cases.update(
                dict.fromkeys(
                    (
                        "tests/integration/discovery/test_schema_discovery.py::test_discover_defaults_to_whole_question_review",
                        "tests/integration/discovery/infrastructure/test_stage_order.py",
                    )
                )
            )
        if {"documents", "inference"} <= set(self.extras):
            cases.update(
                dict.fromkeys(
                    (
                        "tests/integration/discovery/infrastructure/test_offline_recovery.py",
                        "tests/integration/discovery/infrastructure/test_checkpoint_compatibility.py",
                        "tests/integration/discovery/test_discovery_decisions.py::test_offline_decisions",
                    )
                )
            )
        if self.name == "combined":
            cases.update(
                dict.fromkeys(
                    (
                        "tests/integration/modeling/interchange/test_json_schema_projection.py",
                        "tests/integration/modeling/interchange/test_reviewed_projections.py",
                    )
                )
            )
        return tuple(cases)

    def spec(self, *, artifact: Path) -> str:
        """Use only the requested extras and a verified local artifact."""
        suffix = "[" + ",".join(self.extras) + "]" if self.extras else ""
        return f"domain-kernel{suffix} @ {artifact.resolve().as_uri()}"


class _Metadata(BaseModel):
    version: str
    dependencies: list[str]
    extras: dict[str, list[str]] = Field(alias="optional-dependencies")

    def check_requirements(self, declared: Iterable[str]) -> None:
        """Require the same PEP 508 dependencies in the project, wheel, sdist and installation."""
        expected = Counter(Requirement(spec) for spec in self.dependencies)
        for extra, specs in self.extras.items():
            for spec in specs:
                req = Requirement(spec)
                marker = f"extra == '{extra}'"
                req.marker = Marker(f"({req.marker}) and {marker}" if req.marker else marker)
                expected[req] += 1
        if Counter(Requirement(spec) for spec in declared) != expected:
            raise ValueError("SDK metadata requirements differ from the project")


@cache
def project_metadata() -> _Metadata:
    """Read the same project identity for archive and pristine SDK validation."""
    return _Metadata.model_validate(tomllib.loads((ROOT / "pyproject.toml").read_text())["project"])


def _source_files() -> dict[str, bytes]:
    """Use only the SDK files represented by the candidate revision."""
    paths = subprocess.check_output(
        [  # noqa: S607 - fixed local Git query
            "git",
            "ls-files",
            "-z",
            "--cached",
            "--others",
            "--exclude-standard",
            "--",
            "src/domain_kernel",
        ],
        cwd=ROOT,
    )
    return {
        name.removeprefix("src/"): (ROOT / name).read_bytes()
        for name in paths.decode().split("\0")
        if name and (ROOT / name).is_file()
    }


def _package_metadata(wheel: Path, source: Path) -> tuple[bytes, bytes]:
    """Reject extra, absent or changed SDK files in either archive, including local caches."""
    expected = _source_files()
    with ZipFile(wheel) as archive:
        files = [
            p
            for p in archive.infolist()
            if p.filename.startswith("domain_kernel/") and not p.is_dir()
        ]
        if len(files) != len(expected) or {p.filename: archive.read(p) for p in files} != expected:
            raise ValueError("Unexpected wheel SDK files")
        (entry,) = [p for p in archive.namelist() if p.endswith(".dist-info/METADATA")]
        wheel_info = archive.read(entry)
    remaining = expected.copy()
    source_info: bytes | None = None
    with tarfile.open(source, mode="r:gz") as bundle:
        for member in bundle:
            name = member.name.partition("/")[2]
            if member.isdir() or not (name == "PKG-INFO" or name.startswith("src/domain_kernel/")):
                continue
            if not member.isfile() or (stream := bundle.extractfile(member)) is None:
                raise ValueError("Invalid source archive entry")
            with stream:
                data = stream.read()
            if name == "PKG-INFO" and source_info is None:
                source_info = data
            elif remaining.pop(name.removeprefix("src/"), None) != data:
                raise ValueError("Unexpected source distribution SDK files")
    if remaining or source_info is None:
        raise ValueError("Missing source distribution metadata or SDK files")
    return wheel_info, source_info


class ConsumerMatrix:
    """Reconcile the approved list with project, distribution and runtime metadata."""

    @staticmethod
    def rows() -> tuple[InstallationRow, ...]:
        """Return one interpreter's unique installations."""
        return (
            InstallationRow(name="core-wheel"),
            InstallationRow(name="core-sdist", source=True),
            *(InstallationRow(name=name, extras=(name,)) for name in EXTRAS),
            *(
                InstallationRow(name=f"documents+{ext}", extras=("documents", ext))
                for ext in ("documents-specialty", "documents-media", "inference")
            ),
            InstallationRow(name="combined", extras=EXTRAS),
        )

    @staticmethod
    def check_extras(*, declared: set[str]) -> None:
        """Reject omitted, additional and unrecognized extras."""
        if declared != set(EXTRAS) or declared != set(CHECKS):
            msg = f"Reconcile declared extras with D1: {sorted(declared)}"
            raise ValueError(msg)

    @staticmethod
    def artifacts(*, wheel: Path, source: Path) -> dict[str, str]:
        """Verify project and both built packages before dispatching rows."""
        project = project_metadata()
        ConsumerMatrix.check_extras(declared=set(project.extras))
        if project.extras["discovery-workflow"]:
            raise ValueError("The discovery-workflow compatibility extra must remain empty")
        for data in _package_metadata(wheel, source):
            info = BytesParser().parsebytes(data)
            if info["Name"] != "domain-kernel" or info["Version"] != project.version:
                raise ValueError("Wrong distribution or version")
            ConsumerMatrix.check_extras(declared=set(info.get_all("Provides-Extra", [])))
            project.check_requirements(info.get_all("Requires-Dist", []))
        return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in (wheel, source)}
