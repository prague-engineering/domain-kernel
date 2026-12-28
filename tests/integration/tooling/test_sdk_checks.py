"""Exercise CI's parallel SDK selection and coverage aggregation on a small project."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest
from pydantic import BaseModel

from development.consumer_install.matrix import ROOT

pytestmark = pytest.mark.integration


class _Coverage(BaseModel):
    totals: dict[str, float]


@pytest.mark.parametrize("fail", [False, True])
def test_sdk_workers_cover_each_case_once_and_propagate_failure(
    tmp_path: Path, *, fail: bool
) -> None:
    _ = (tmp_path / "pyproject.toml").write_text(
        """[tool.pytest.ini_options]
testpaths = ["tests"]
markers = ["notebook"]
[tool.coverage.run]
source = ["sample"]
branch = true
patch = ["subprocess"]
"""
    )
    groups = ("integration/discovery", "integration/review", "integration/sdk", "new")
    source = tmp_path / "sample.py"
    _ = source.write_text("".join(f"def case_{i}():\n    return {i}\n" for i in range(len(groups))))
    for i, group in enumerate(groups):
        directory = tmp_path / "tests" / group
        directory.mkdir(parents=True)
        _ = (directory / f"test_{i}.py").write_text(
            f"""import pytest, sample
def test_{i}(): assert sample.case_{i}() == {i + int(fail and i == 1)}
@pytest.mark.notebook
def test_notebook(): assert False
"""
        )
    report = tmp_path / "report"
    bash = shutil.which("bash")
    assert bash
    result = subprocess.run(  # noqa: S603 - run the checked-in CI script in an isolated project.
        [bash, ROOT / "development/check_sdk.sh", report],
        cwd=tmp_path,
        env={"PATH": os.pathsep.join((str(Path(sys.executable).parent), os.environ["PATH"]))},
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        check=False,
        timeout=90,
    )

    assert (result.returncode != 0) == fail, result.stdout
    cases = [
        case.attrib["name"]
        for xml in report.glob("*.xml")
        for case in ET.parse(xml).iter("testcase")  # noqa: S314 - local pytest fixture
    ]
    assert sorted(cases) == [f"test_{i}" for i in range(len(groups))], result.stdout
    if fail:
        assert "FAILED tests/integration/review" in result.stdout
    else:
        coverage = _Coverage.model_validate_json((report / "coverage.json").read_bytes())
        assert coverage.totals["missing_lines"] == 0
