"""Identify the interpreter and checkout that produced each locked SDK JUnit report."""

from __future__ import annotations

import sys
from typing import TYPE_CHECKING

import pytest

from development.consumer_install.report import revision

if TYPE_CHECKING:
    from collections.abc import Callable


@pytest.fixture(scope="session", autouse=True)
def record_control_source(
    pytestconfig: pytest.Config, record_testsuite_property: Callable[[str, str], None]
) -> None:
    """Capture identity at test time, before the separate control exporter runs."""
    if pytestconfig.getoption("xmlpath"):
        record_testsuite_property("dk.python", f"{sys.version_info.major}.{sys.version_info.minor}")
        record_testsuite_property("dk.revision", revision())
