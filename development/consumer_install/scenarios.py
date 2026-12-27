"""Require reviewed case identities even if pytest collection or CI selectors change."""

from __future__ import annotations

import sys
import tomllib
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path
from typing import TYPE_CHECKING

from pydantic import BaseModel

from development.consumer_install.matrix import PYTHONS

if TYPE_CHECKING:
    from development.consumer_install.matrix import InstallationRow


class _Catalogue(BaseModel):
    installed: dict[str, tuple[str, ...]]
    controls: dict[str, tuple[str, ...]]
    profiles: dict[str, tuple[str, ...]]


_CATALOGUE = _Catalogue.model_validate(
    tomllib.loads(Path(__file__).with_name("scenarios.toml").read_text())
)


def installed_cases(row: InstallationRow) -> set[tuple[str, str]]:
    """Expand selectors against the reviewed catalogue, never the collected suite."""
    cases: set[tuple[str, str]] = set()
    for selector in row.tests:
        path, _, test = selector.partition("::")
        module = path.removesuffix(".py").replace("/", ".")
        names = {
            name
            for name in _CATALOGUE.installed.get(module, ())
            if not test or name.partition("[")[0] == test
        }
        if not names:
            raise ValueError("Unregistered consumer selector: " + selector)
        cases.update((module, name) for name in names)
    required = set(_CATALOGUE.profiles[row.name])
    if {module.rsplit(".", 1)[-1] for module, _ in cases} != required:
        raise ValueError("Incomplete consumer suite for " + row.name)
    if row.name == "combined" and cases != {
        (m, c) for m, variants in _CATALOGUE.installed.items() for c in variants
    }:
        raise ValueError("Incomplete combined consumer catalogue")
    return cases


def control_ids() -> set[str]:
    """Return all required controls, including every parameter variant."""
    return {f"{module}.{case}" for module, cases in _CATALOGUE.controls.items() for case in cases}


def require_exact(*, expected: set[str], observed: tuple[str, ...]) -> None:
    """Reject duplicate, missing or substituted observations independently of order."""
    counts = Counter(observed)
    if not expected or counts != Counter(list(expected)):
        invalid = expected ^ counts.keys() | {key for key, count in counts.items() if count != 1}
        raise ValueError("Missing or unexpected mandatory cases: " + str(sorted(invalid)))


class ControlReport(BaseModel):
    """Report only the reviewed control IDs with successful raw test outcomes."""

    python: str
    revision: str
    passed: tuple[str, ...]

    @classmethod
    def from_junit(cls, *, paths: list[Path], source: str) -> ControlReport:
        """Read the real locked SDK run. Never give credit for skipped controls."""
        python = f"{sys.version_info.major}.{sys.version_info.minor}"
        expected = {"dk.python": [python], "dk.revision": [source]}
        passed: list[str] = []
        for path in paths:
            root = ET.parse(path).getroot()  # noqa: S314 - local pytest output only
            # pytest writes a single suite. Every shard must originate from this run's target.
            if root.tag == "testsuites" and len(root) == 1:
                root = root[0]
            identity = {
                name: [
                    prop.get("value")
                    for prop in root.findall(f"./properties/property[@name='{name}']")
                ]
                for name in expected
            }
            if root.tag != "testsuite" or identity != expected:
                msg = f"Unverified control source in {path.name}"
                raise ValueError(msg)
            for case in root.findall("testcase"):
                module = case.attrib["classname"]
                if module not in _CATALOGUE.controls:
                    continue
                key = module + "." + case.attrib["name"]
                if any(case.find(name) is not None for name in ("error", "failure", "skipped")):
                    raise ValueError("Unsuccessful control: " + key)
                passed.append(key)
        require_exact(expected=control_ids(), observed=tuple(passed))
        return cls(
            python=python,
            revision=source,
            passed=tuple(sorted(passed)),
        )


def check_controls(*, reports: Path, source: str) -> None:
    """Require both interpreters on the same candidate."""
    remaining = set(PYTHONS)
    for path in reports.rglob("controls.json"):
        report = ControlReport.model_validate_json(path.read_bytes())
        if report.revision != source or report.python not in remaining:
            raise ValueError("Mismatched or duplicate control report")
        remaining.remove(report.python)
        require_exact(expected=control_ids(), observed=report.passed)
    if remaining:
        raise ValueError("Missing control reports for " + str(sorted(remaining)))
