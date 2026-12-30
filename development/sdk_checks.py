"""Run one SDK group, then check every result against an independent pytest collection."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Final

import pytest
from coverage import CoverageData

from development.consumer_install.report import revision
from development.consumer_install.scenarios import require_exact

GROUPS: Final = (
    "schema",
    "extraction",
    "pipeline",
    "execution",
    "discovery",
    "review",
    "workspace",
    "integration",
    "unit",
)
_PYTHON: Final = f"{sys.version_info.major}.{sys.version_info.minor}"
_DISCOVERY: Final = "tests/integration/discovery/"
# The slowest discovery modules dominate a directory-only split. New modules
# still belong to discovery, and new integration directories have a catch-all.
_MODULES: Final = {
    "test_schema_discovery.py": "schema",
    "test_proposal_extraction.py": "extraction",
    "test_evidence_bound_discovery.py": "extraction",
    "test_endpoint_repair.py": "extraction",
    "test_connected_pipeline.py": "pipeline",
    "test_connected_admission.py": "pipeline",
    "test_managed_delivery.py": "pipeline",
    "test_proposal_pipeline.py": "pipeline",
    "test_discovery_decisions.py": "pipeline",
    "test_attempt_recovery.py": "execution",
    "test_execution_limits.py": "execution",
}


def _group(item: pytest.Item) -> str:
    if item.get_closest_marker("integration") is None:
        return "unit"
    path = item.nodeid.partition("::")[0]
    if path.startswith(_DISCOVERY):
        return _MODULES.get(path.removeprefix(_DISCOVERY), "discovery")
    if path.startswith("tests/integration/review/"):
        return "review"
    if path.startswith(("tests/integration/sdk/", "tests/integration/reconciliation/")):
        return "workspace"
    return "integration"


class _Selection:
    """Narrow one worker only after pytest has applied its ordinary marker rules."""

    def __init__(self, group: str) -> None:
        self.group: str = group

    @pytest.hookimpl(trylast=True)
    def pytest_collection_modifyitems(
        self, config: pytest.Config, items: list[pytest.Item]
    ) -> None:
        selected: list[pytest.Item] = []
        excluded: list[pytest.Item] = []
        for item in items:
            if _group(item) == self.group:
                item.user_properties.append(("dk.nodeid", item.nodeid))
                selected.append(item)
            else:
                excluded.append(item)
        config.hook.pytest_deselected(items=excluded)
        items[:] = selected


class _Collection:
    """Capture the original SDK command's selection without installing a worker filter."""

    def __init__(self) -> None:
        self.expected: dict[str, set[str]] = {name: set() for name in GROUPS}

    def pytest_collection_finish(self, session: pytest.Session) -> None:
        for item in session.items:
            self.expected[_group(item)].add(item.nodeid)
        if sum(map(len, self.expected.values())) != len(session.items):
            raise ValueError("Duplicate SDK test IDs in collection")


def _identity(directory: Path, group: str, source: str) -> str:
    # Bind the raw coverage and test records to the same checkout and interpreter.
    # A retry can reuse successful siblings from the same run and revision.
    files = ("pytest.xml", "coverage.data")
    digests = {name: hashlib.sha256((directory / name).read_bytes()).hexdigest() for name in files}
    identity = {"revision": source, "python": _PYTHON, "group": group, "files": digests}
    return json.dumps(identity, sort_keys=True) + "\n"


def _run(*, group: str, output: Path) -> None:
    output.mkdir(parents=True)
    source = revision()
    os.environ["COVERAGE_FILE"] = str(output.resolve() / "coverage.data")
    # Keep the exact pre-commit selector for units. The independent collection
    # below also rejects any accidental overlap with the notebook suite.
    marker = "not integration" if group == "unit" else "not notebook"
    result = pytest.main(
        [
            "-x",
            "-v",
            "-m",
            marker,
            "--cov",
            "--cov-report=",
            "--durations=10",
            f"--junitxml={output / 'pytest.xml'}",
        ],
        plugins=[_Selection(group)],
    )
    if result:
        raise SystemExit(result)
    _ = (output / "identity.json").write_text(_identity(output, group, source))


def _cases(path: Path) -> tuple[str, ...]:
    root = ET.parse(path).getroot()  # noqa: S314 - same-run pytest output with verified digest
    if root.tag != "testsuites" or len(root) != 1:
        raise ValueError("Expected one SDK suite")
    suite = root[0]
    cases = suite.findall("testcase")
    if (
        suite.tag != "testsuite"
        or suite.get("tests") != str(len(cases))
        or suite.get("failures") != "0"
        or suite.get("errors") != "0"
        or any(case.find("error") is not None or case.find("failure") is not None for case in cases)
    ):
        raise ValueError("Incomplete or failed SDK suite")
    ids: list[str] = []
    for case in cases:
        (identity,) = case.findall("./properties/property[@name='dk.nodeid']")
        ids.append(identity.attrib["value"])
    return tuple(ids)


def _combine(*, reports: Path, output: Path) -> None:
    prefix = f"sdk-{_PYTHON}-"
    require_exact(
        expected={prefix + group for group in GROUPS},
        observed=tuple(path.name for path in reports.iterdir()),
    )
    collection = _Collection()
    result = pytest.main(["--collect-only", "-qq", "-m", "not notebook"], plugins=[collection])
    if result:
        raise SystemExit(result)

    source = revision()
    output.mkdir(parents=True)
    combined = CoverageData(basename=output / ".coverage")
    for group, expected in collection.expected.items():
        directory = reports / (prefix + group)
        if (directory / "identity.json").read_text() != _identity(directory, group, source):
            msg = f"Mismatched SDK results for {group}"
            raise ValueError(msg)
        require_exact(expected=expected, observed=_cases(directory / "pytest.xml"))
        data = CoverageData(basename=directory / "coverage.data")
        data.read()
        if not data.has_arcs() or not data.measured_files():
            msg = f"Missing branch coverage for {group}"
            raise ValueError(msg)
        combined.update(data)
        _ = sys.stdout.write(f"Verified {group} ({len(expected)} cases)\n")
    combined.write()


class _Options(argparse.Namespace):
    group: str | None = None
    reports: Path | None = None
    output: Path = Path()


def main() -> None:
    """Run a group or reconstruct one complete coverage database."""
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    _ = mode.add_argument("--group", choices=GROUPS)
    _ = mode.add_argument("--reports", type=Path)
    _ = parser.add_argument("--output", type=Path, required=True)
    options = parser.parse_args(namespace=_Options())
    if options.group is not None:
        _run(group=options.group, output=options.output)
    elif options.reports is not None:
        _combine(reports=options.reports, output=options.output)


if __name__ == "__main__":
    main()
