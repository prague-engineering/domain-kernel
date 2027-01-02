"""Observe runtime packages and separate isolated build selections from the pinned uv."""

from __future__ import annotations

import platform as host_platform
import re
import subprocess
from collections import Counter
from datetime import datetime, timedelta
from functools import cache
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import unquote, urlsplit

from packaging.utils import canonicalize_name, parse_wheel_filename
from pydantic import BaseModel, TypeAdapter

from development.consumer_install import pillow
from development.consumer_install.matrix import EXTRAS, ROOT, UV_VERSION, project_metadata
from development.consumer_install.policy import DependencyPolicy, Distribution

if TYPE_CHECKING:
    from development.consumer_install.installer import IndependentInstaller
    from development.consumer_install.matrix import InstallationRow


class _Origin(BaseModel):
    url: str


class Inventory(BaseModel):
    """Pristine observations from the target interpreter."""

    packages: tuple[Distribution, ...]
    python: str
    platform: str
    machine: str
    system: str
    implementation: str
    site: Path
    url: str

    @property
    def indexed(self) -> dict[str, Distribution]:
        """Reject ambiguous names rather than keeping the last duplicate."""
        result = {str(canonicalize_name(p.name)): p for p in self.packages}
        if len(result) != len(self.packages):
            raise ValueError("Duplicate distribution")
        return result

    def verify_target(self, *, python: str, system: str, artifact: str) -> None:
        """Bind the pristine observation to the declared interpreter, system and input."""
        sdk = self.indexed.get("domain-kernel")
        project = project_metadata()
        if sdk is None or sdk.version != project.version or sorted(sdk.extras) != sorted(EXTRAS):
            raise ValueError("Installed SDK metadata differs from the verified distribution")
        project.check_requirements(sdk.requires)
        origin = urlsplit(_Origin.model_validate_json(self.url).url)
        if (
            self.implementation != "CPython"
            or not self.python.startswith(python + ".")
            or self.system != system
            or origin.scheme != "file"
            or Path(unquote(origin.path)).name != artifact
            or self.site
            != Path(unquote(origin.path)).parent / f".venv/lib/python{python}/site-packages"
        ):
            raise ValueError("Mismatched inventory identity. Check Python, system and artifact.")

    @classmethod
    def capture(cls, *, installer: IndependentInstaller, artifact: Path) -> Inventory:
        """Check the target location and installed artifact before importing any SDK code."""
        raw = installer.run(
            str(installer.package.executable),
            "-I",
            str(Path(__file__).with_name("inspect_install.py")),
        )
        actual = cls.model_validate_json(raw)
        expected = (installer.workspace / artifact.name).as_uri()
        if _Origin.model_validate_json(actual.url).url != expected:
            raise ValueError("Installed origin differs from the requested distribution")
        actual.verify_target(
            python=installer.python, system=host_platform.system(), artifact=artifact.name
        )
        packages = actual.indexed
        if not actual.site.resolve().is_relative_to(installer.workspace / ".venv") or any(
            Path(p.location) != actual.site for p in actual.packages
        ):
            raise ValueError("Unexpected interpreter or distribution location")
        if "langgraph" in packages or any("sabrina" in key for key in packages):
            raise ValueError("Unexpected graph or reasoning runtime")
        return actual

    def direct(self, *, extras: tuple[str, ...]) -> set[str]:
        """Resolve active metadata edges for the observed target."""
        return DependencyPolicy.closure(
            packages=self.indexed, extras=extras, environment=self.markers()
        )

    def markers(self) -> dict[str, str]:
        """Use the interpreter that produced this observation."""
        return {
            "python_version": self.python.rsplit(".", 1)[0],
            "python_full_version": self.python,
            "implementation_version": self.python,
            "platform_python_implementation": self.implementation,
            "platform_machine": self.machine,
            "platform_system": self.system,
            "sys_platform": self.system.lower(),
        }

    def compare(
        self, *, row: InstallationRow
    ) -> tuple[set[str], dict[str, tuple[str | None, str | None]]]:
        """Export the reference on the host without supplying it to the independent installer."""
        direct = self.direct(extras=row.extras)
        return direct, DependencyPolicy.compare(
            packages=self.indexed, locked=_reference(row.extras), environment=self.markers()
        )


@cache
def _reference(extras: tuple[str, ...]) -> str:
    """Export the frozen reference once per profile from the candidate checkout."""
    return subprocess.check_output(  # noqa: S603 - fixed uv export of the repository graph
        [  # noqa: S607 - pinned uv executable on the host
            "uv",
            "export",
            "--locked",
            "--no-dev",
            "--no-default-groups",
            "--no-emit-project",
            "--no-hashes",
            "--no-annotate",
            "--no-header",
            *(v for extra in extras for v in ("--extra", extra)),
        ],
        cwd=ROOT,
        text=True,
    )


class Selection(BaseModel):
    """One exact registry artifact chosen by the resolver."""

    name: str
    version: str
    filename: str
    role: str


class ResolverLog:
    """Interpret pinned uv events. Cross-check selections with installed versions."""

    @staticmethod
    def verify_install(
        *,
        log: str,
        inventory: Inventory,
        row: InstallationRow,
        artifact: str,
        interval: tuple[datetime, datetime],
    ) -> None:
        """Bind the pinned uv transcript to one local input and its actual installation."""
        target = f"file://<workspace>/{artifact}"
        extras = f"[{','.join(row.extras)}]" if row.extras else ""
        package = f"domain-kernel{extras} @ {target}"
        lines = log.splitlines()

        def records(prefix: str) -> list[str]:
            return [line.removeprefix(prefix) for line in lines if line.startswith(prefix)]

        versions = records("DEBUG uv ")
        if (
            len(versions) != 1
            or versions[0].split(" ", 1)[0] != UV_VERSION
            or records("DEBUG Checking for Python interpreter at path ") != ["`.venv/bin/python`"]
            or records("DEBUG Using Python ") != [f"{inventory.python} environment at: .venv"]
            or records("DEBUG At least one requirement is not satisfied: ") != [package]
        ):
            raise ValueError("Mismatched resolver invocation")
        expected = Counter(
            f"{name}=={dist.version}" + (f" (from {target})" if name == "domain-kernel" else "")
            for name, dist in inventory.indexed.items()
        )
        if (
            Counter(records(" + ")) != expected
            or records(" - ")
            or records(" ~ ")
            or [value.partition(" in ")[0] for value in records("Installed ")]
            != [f"{len(expected)} packages"]
        ):
            raise ValueError("Mismatched resolver installation receipt")
        builds = records("DEBUG Performing direct build for ")
        outputs = records("DEBUG Built `domain-kernel @ ")
        expected = [f"domain-kernel @ {target}"] if row.source else []
        if (
            builds != expected
            or [f"domain-kernel @ {s.partition('` into `')[0]}" for s in outputs] != expected
        ):
            raise ValueError("Unexpected resolver build path for SDK artifact")
        cutoffs = records("DEBUG Solving with exclude-newer: global: ")
        if (
            len(cutoffs) != len(records("DEBUG Solving with exclude-newer:"))
            or not cutoffs
            or records("DEBUG Solving with installed Python version: ")
            != [inventory.python] * len(cutoffs)
        ):
            raise ValueError("Missing or inconsistent resolver environment")
        started, audited = interval
        if started.tzinfo is None or audited.tzinfo is None:
            raise ValueError("Missing timezone on resolver evidence")
        suffix = (
            f", pillow: {pillow.CUTOFF}" if pillow.cutoff(profile=row.name, started=started) else ""
        )
        for value in cutoffs:
            global_cutoff, sep, overrides = value.partition(",")
            if sep + overrides != suffix:
                raise ValueError("Unexpected resolver cutoff")
            resolved = datetime.fromisoformat(global_cutoff) + timedelta(days=7)
            if resolved.tzinfo is None or not started <= resolved <= audited:
                raise ValueError("Inconsistent resolver cutoff")

    @classmethod
    def installed(
        cls, *, log: str, inventory: Inventory, direct: set[str]
    ) -> tuple[Selection, ...]:
        """Bind the final runtime selection to the observed target and private-cache fetch."""
        selections = cls.selections(
            log=log, runtime={k: v.version for k, v in inventory.indexed.items()}, direct=direct
        )
        for item in selections:
            if item.name == "pillow" and item.version == "13.1.0" and item.role != "build":
                _verify_pillow_download(log=log, inventory=inventory, filename=item.filename)
        return selections

    @staticmethod
    def selections(*, log: str, runtime: dict[str, str], direct: set[str]) -> tuple[Selection, ...]:
        """Ignore discarded candidates. Require filenames for all final and build packages."""
        candidates: dict[str, set[str]] = {}
        for match in re.finditer(
            r"^DEBUG Selecting: (\S+==\S+) \[compatible\] \(([^)]+)\)$", log, re.MULTILINE
        ):
            candidates.setdefault(match[1], set()).add(match[2])
        builds = _build_phases(log)
        result: list[Selection] = []
        selected = [
            (f"{name}=={version}", "direct" if name in direct else "transitive")
            for name, version in runtime.items()
            if name != "domain-kernel"
        ]
        selected.extend((key, "build") for key in sorted(builds))
        for key, role in selected:
            files = candidates.get(key, set())
            if len(files) != 1:
                msg = f"Unverified resolver selection {key}"
                raise ValueError(msg)
            (filename,) = files
            if not filename.endswith(".whl") and f"DEBUG Built `{key}` into `" not in log:
                raise ValueError("Missing fresh isolated build for " + key)
            name, version = key.split("==")
            result.append(Selection(name=name, version=version, filename=filename, role=role))
        return tuple(result)


def _verify_pillow_download(*, log: str, inventory: Inventory, filename: str) -> None:
    """Check the final fetch separately from metadata and discarded resolver candidates."""
    # Pinned uv may fetch a source archive while solving to build its metadata.
    # Wheels with PyPI metadata are fetched after resolution in our empty cache.
    if filename.endswith(".whl"):
        phases = list(
            re.finditer(r"^(Resolved|Prepared|Installed) \d+ packages? in .+$", log, re.MULTILINE)
        )
        if [m[1] for m in phases] != ["Resolved", "Prepared", "Installed"]:
            raise ValueError("Missing Pillow download phase")
        log = log[phases[0].end() : phases[1].start()]
        marker = "DEBUG Identified uncached distribution: pillow==13.1.0"
        if log.splitlines().count(marker) != 1:
            raise ValueError("Missing or ambiguous Pillow download plan")
    downloads: set[str] = set()
    for match in re.finditer(r"^DEBUG Sending fresh GET request for: (\S+)$", log, re.MULTILINE):
        url = match[1]
        name = unquote(urlsplit(url).path.rsplit("/", 1)[-1])
        if not re.fullmatch(r"pillow-13\.1\.0(?:-.+\.whl|\.tar\.gz)", name):
            continue
        if not url.startswith("https://files.pythonhosted.org/packages/"):
            raise ValueError("Unexpected Pillow download origin")
        downloads.add(name)
    if downloads != {filename}:
        raise ValueError("Inconsistent Pillow download")
    if filename.endswith(".whl"):
        interpreter = "cp" + "".join(inventory.python.split(".")[:2])
        tags = parse_wheel_filename(filename)[3]
        if not any(tag.interpreter == tag.abi == interpreter for tag in tags):
            raise ValueError("Incompatible Pillow interpreter")


def _build_phases(log: str) -> set[str]:
    """Cross-check uv's per-environment requests against each install summary, including repeats."""
    installed: dict[str, set[str]] = {}
    phases: Counter[frozenset[str]] = Counter()
    for match in re.finditer(
        r"^DEBUG Installing (`.+`) in `([^`]+/builds-v[0-9]+/[^`]+)`$", log, re.MULTILINE
    ):
        keys = set(match[1][1:-1].split("`, `"))
        prior = installed.setdefault(match[2], set())
        if delta := keys - prior:
            phases[frozenset(delta)] += 1
        prior.update(keys)
    summaries = Counter(
        frozenset(m[1].split(", "))
        for m in re.finditer(
            r"^DEBUG Installing (?:extra )?build requirements?: (.+)$", log, re.MULTILINE
        )
    )
    # The initial requirements can disappear together with their install
    # summary. Count the independently named source builds and PEP 517
    # environments as well. A reused metadata environment is counted once.
    owners = Counter(
        match[1]
        for match in re.finditer(
            r"^DEBUG (?:Preparing metadata|Creating build environment) for: (.+)$",
            log,
            re.MULTILINE,
        )
    )
    completed = Counter(
        m[1] for m in re.finditer(r"^DEBUG Built `([^`]+)` into `", log, re.MULTILINE)
    )
    builtin = Counter(
        m[1] for m in re.finditer(r"^DEBUG Performing direct build for (.+)$", log, re.MULTILINE)
    )
    records = [m[1] for m in re.finditer(r"^DK build environments (.*)$", log, re.MULTILINE)]
    if len(records) != 1 or TypeAdapter(dict[str, list[str]]).validate_json(records[0]) != {
        name: sorted(keys) for name, keys in installed.items()
    }:
        raise ValueError("Incomplete isolated build inventory: backend environment mismatch")
    if (
        not (completed <= owners + builtin)
        or not (builtin <= completed)
        or any(not name.startswith("domain-kernel @ file:") for name in builtin)
        or owners.total() != len(installed)
        or owners.total() != log.count("DEBUG Creating PEP 517 build environment")
        or phases != summaries
        or len(installed) != log.count("DEBUG Resolving build requirements")
        or phases.total()
        != len(installed) + log.count("DEBUG Installing extra requirements for build backend")
    ):
        raise ValueError("Incomplete isolated build inventory")
    return {key for phase in phases for key in phase}
