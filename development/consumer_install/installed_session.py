"""Stamp each detached test suite from the installed interpreter at execution time."""

from __future__ import annotations

import hashlib
import os
import platform
import sys
import sysconfig
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from collections.abc import Callable


@pytest.fixture(scope="session", autouse=True)
def record_installation(record_testsuite_property: Callable[[str, str], None]) -> None:
    """Bind the suite to this exact disposable installation and its input wheel."""
    (wheel,) = Path(sys.prefix).parent.glob("domain_kernel-*.whl")
    record_testsuite_property("dk.python", platform.python_version())
    record_testsuite_property("dk.install", sysconfig.get_path("purelib"))
    record_testsuite_property("dk.wheel", hashlib.sha256(wheel.read_bytes()).hexdigest())
    record_testsuite_property("dk.profile", os.environ["DK_TEST_PROFILE"])
    record_testsuite_property("dk.revision", os.environ["DK_TEST_REVISION"])
