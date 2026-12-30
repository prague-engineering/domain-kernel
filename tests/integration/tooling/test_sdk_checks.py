"""Exercise independently retryable SDK jobs against a real pytest collection."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
from typing import TYPE_CHECKING
from xml.etree import ElementTree as ET

import pytest
from coverage import CoverageData
from pydantic import JsonValue, TypeAdapter

from development.consumer_install.matrix import ROOT

if TYPE_CHECKING:
    from pathlib import Path

pytestmark = pytest.mark.integration
_FILES = {
    "schema": "integration/discovery/test_schema_discovery",
    "extraction": "integration/discovery/test_proposal_extraction",
    "pipeline": "integration/discovery/test_connected_pipeline",
    "execution": "integration/discovery/test_execution_limits",
    "discovery": "integration/discovery/test_new",
    "review": "integration/review/test_reviews",
    "workspace": "integration/sdk/test_workspace",
    "integration": "new/test_future",
    "unit": "unit/test_new",
}
_PYTHON = f"{sys.version_info.major}.{sys.version_info.minor}"


def _run(root: Path, *args: str, succeeds: bool = True) -> str:
    result = subprocess.run(  # noqa: S603 - Run the checked-in verifier on a local fixture.
        [sys.executable, "-u", "-m", "development.sdk_checks", *args],
        cwd=root,
        env={"PATH": os.environ["PATH"], "PYTHONPATH": str(ROOT)},
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        check=False,
        timeout=90,
    )
    assert (result.returncode == 0) == succeeds, result.stdout
    return result.stdout


def _project(root: Path) -> None:
    _ = (root / "pyproject.toml").write_text(
        """[tool.pytest.ini_options]
testpaths = ["tests"]
markers = ["integration", "notebook"]
addopts = ["--import-mode=importlib"]
asyncio_default_fixture_loop_scope = "function"
[tool.coverage.run]
source = ["sample"]
branch = true
patch = ["subprocess"]
"""
    )
    _ = (root / "sample.py").write_text(
        "".join(f"def {name}(): return '{name}'\n" for name in _FILES)
        + "def child():\n    return 42\n"
    )
    for name, path in _FILES.items():
        target = root / "tests" / f"{path}.py"
        target.parent.mkdir(parents=True, exist_ok=True)
        marker = "" if name == "unit" else "@pytest.mark.integration"
        _ = target.write_text(
            f"""import pytest, sample, subprocess, sys
{marker}
@pytest.mark.parametrize('value', ['one', 'two'])
def test_{name}(value):
    assert sample.{name}() == '{name}'
    if '{name}' == 'unit':
        code = 'import sample; assert sample.child() == 42'
        subprocess.run([sys.executable, '-c', code], check=True)
@pytest.mark.integration
@pytest.mark.notebook
def test_notebook(): assert False
"""
        )


def test_group_failure_is_visible_before_aggregation(tmp_path: Path) -> None:
    _project(tmp_path)
    target = tmp_path / "tests/integration/review/test_reviews.py"
    _ = target.write_text(
        target.read_text().replace("assert sample.review()", "assert False and sample.review()")
    )
    result = _run(tmp_path, "--group", "review", "--output", "results", succeeds=False)
    assert "FAILED tests/integration/review" in result


def test_single_group_retry_keeps_every_case_and_subprocess(tmp_path: Path) -> None:
    _project(tmp_path)
    recovery = tmp_path / "tests/integration/discovery/test_attempt_recovery.py"
    _ = recovery.write_text(
        """import pytest, sample
@pytest.mark.integration
def test_recovery(): assert sample.execution() == 'execution'
"""
    )
    reports = tmp_path / "reports"
    for group in _FILES:
        directory = reports / f"sdk-{_PYTHON}-{group}"
        _ = _run(tmp_path, "--group", group, "--output", str(directory))
        cases = ET.parse(directory / "pytest.xml").findall(".//testcase")  # noqa: S314 - local pytest fixture
        expected = [f"test_{group}[one]", f"test_{group}[two]"]
        if group == "execution":
            expected.insert(0, "test_recovery")
        assert [x.get("name") for x in cases] == expected

    original = reports / f"sdk-{_PYTHON}-discovery"
    _ = shutil.move(original, tmp_path / "old")
    args = ("--reports", str(reports), "--output", "merged")
    assert "discovery" in _run(tmp_path, *args, succeeds=False)
    _ = _run(tmp_path, "--group", "discovery", "--output", str(original))
    _ = _run(tmp_path, *args)

    data = CoverageData(basename=tmp_path / "merged/.coverage")
    data.read()
    assert data.has_arcs()
    assert set(data.lines(str(tmp_path / "sample.py")) or []) == set(range(1, len(_FILES) + 3))
    _reject_mixed_results(tmp_path, original)


def _reject_mixed_results(root: Path, group: Path) -> None:
    record = group / "identity.json"
    original = record.read_text()
    metadata = TypeAdapter(dict[str, JsonValue]).validate_json(original)
    for field in ("revision", "python", "group"):
        _ = record.write_text(json.dumps({**metadata, field: "foreign"}, sort_keys=True) + "\n")
        result = _run(root, "--reports", "reports", "--output", field, succeeds=False)
        assert "Mismatched SDK results for discovery" in result
    _ = record.write_text(original)
    report = group / "pytest.xml"
    before = report.read_text()
    duplicate = before.replace("test_discovery[two]", "test_discovery[one]")
    assert duplicate != before
    _ = report.write_text(duplicate)
    assert "Mismatched SDK results" in _run(
        root, "--reports", "reports", "--output", "damaged", succeeds=False
    )
    # Even an internally consistent worker report must match the independent collection.
    files = metadata["files"]
    assert isinstance(files, dict)
    files["pytest.xml"] = hashlib.sha256(report.read_bytes()).hexdigest()
    _ = record.write_text(json.dumps(metadata, sort_keys=True) + "\n")
    assert "mandatory cases" in _run(
        root, "--reports", "reports", "--output", "duplicate", succeeds=False
    )
