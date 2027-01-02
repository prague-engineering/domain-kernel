"""Cross-check pristine installation records against the selected consumer and package."""

from __future__ import annotations

import re
from collections import Counter
from datetime import datetime
from typing import TYPE_CHECKING, Final

from pydantic import BaseModel, TypeAdapter

from development.consumer_install import pillow
from development.consumer_install.measurements import measurements
from development.consumer_install.observer import process_tag
from development.consumer_install.scenarios import installed_cases
from development.consumer_install.tools import HarnessTools
from development.package_profiles import CHECKS

if TYPE_CHECKING:
    from pathlib import Path

    from development.consumer_install.inventory import Inventory
    from development.consumer_install.matrix import InstallationRow

_PYTHON: Final = "<workspace>/.venv/bin/python"
_QUICKSTART: Final = (
    "Received version: 1.0.0",
    "Reviewed concept: recruitment-ai-system",
    "Recorded publisher: demo:reviewer",
    "Purpose maximum: 2",
    "Received version: 1.1.0",
    "Reviewed concept: recruitment-ai-system",
    "Recorded publisher: demo:reviewer",
    "Purpose maximum: 3",
)


def check_isolation(
    path: Path, *, expected: list[str] | None = None, children: list[str] | None = None
) -> None:
    """Require a paired event for each process, including the detached child readers."""
    active: set[str] = set()
    observed: list[str] = []
    for line in path.read_text().splitlines():
        event, _, identity = line.partition(" ")
        pid, _, tag = identity.partition(":")
        if not pid.isdecimal() or not re.fullmatch(r"[a-f0-9]{64}", tag):
            raise ValueError("Failed isolation observation: " + line)
        if event == "started" and identity not in active:
            observed.append(tag)
            active.add(identity)
        elif event == "finished" and identity in active:
            active.remove(identity)
        else:
            raise ValueError("Failed isolation observation: " + line)
    if active or not observed:
        raise ValueError("Failed isolation observation: incomplete process records")
    if expected is not None and [tag for tag in observed if tag in expected] != expected:
        raise ValueError("Failed isolation observation: missing or reordered process")
    if children is not None:
        counts = Counter(observed)
        if any(counts[tag] != number for tag, number in Counter(children).items()):
            raise ValueError("Failed isolation observation: missing child process")


def child_tags(row: InstallationRow, *, site: Path) -> list[str]:
    """The quickstart, recovery and authorized resume each use detached interpreters."""
    tags = [process_tag(["-I", "-c"], site=site)] if not row.extras else []
    for _, case in installed_cases(row):
        for _, fields in measurements(case):
            if command := fields.get("command"):
                args = TypeAdapter(list[str]).validate_python(command)
                tags.append(process_tag(args[1:], site=site))
    return tags


def expected_commands(
    *,
    row: InstallationRow,
    artifact: str,
    inventory: Inventory,
    tools: HarnessTools,
    started: datetime,
) -> list[list[str]]:
    """Specify the complete order including pre-tool journeys and the second inventory."""
    extras = f"[{','.join(row.extras)}]" if row.extras else ""
    target = f"domain-kernel{extras} @ file://<workspace>/{artifact}"
    python = inventory.python.rsplit(".", 1)[0]
    modules = [
        case.module
        for name, case in CHECKS.items()
        if case.module and (not row.extras or name in row.extras)
    ]
    if "ontology" in row.extras:
        modules.append("pyshacl")
    check = ["uv", "pip", "check", "--no-config", "--python", _PYTHON]
    inspect = [_PYTHON, "-I", "<checkout>/development/consumer_install/inspect_install.py"]
    commands = [
        ["uv", "--version"],
        ["uv", "venv", "--no-config", "--python", f"python{python}", ".venv"],
        [
            _PYTHON,
            "-I",
            "-c",
            """import sys,importlib.metadata as m
print(sys.version_info[1],len([*m.distributions()]))""",
        ],
        [
            "uv",
            "-v",
            "pip",
            "install",
            "--no-config",
            "--exclude-newer",
            "7 days",
            *(
                ("--exclude-newer-package", f"pillow={pillow.CUTOFF}")
                if pillow.cutoff(profile=row.name, started=started)
                else ()
            ),
            "--python",
            _PYTHON,
            target,
        ],
        ["uv", "pip", "freeze", "--no-config", "--python", _PYTHON],
        check,
        inspect,
        [
            _PYTHON,
            "-I",
            "<workspace>/probe/probe.py",
            "present" if row.extras else "absent",
            *modules,
        ],
    ]
    if row.tests:
        commands.append(
            [
                _PYTHON,
                "-E",
                "-s",
                "-m",
                "development.consumer_install.journeys",
                *(e for e in row.extras if not e.startswith("documents-")),
            ]
        )
    if not row.extras:
        commands.extend(
            [
                [_PYTHON, "-I", "<workspace>/recruitment_quickstart/recruitment_quickstart.py"],
                [_PYTHON, "-I", "consumer.py"],
            ]
        )
    commands.extend(
        [_PYTHON, "-I", f"<workspace>/{name}/documents.py", name]
        for name in ("specialty", "media")
        if "documents" in row.extras and "documents-" + name in row.extras
    )
    if row.tests:
        if tools.pins:
            commands.append(
                [
                    "uv",
                    "pip",
                    "install",
                    "--no-config",
                    "--exclude-newer",
                    "7 days",
                    "--no-deps",
                    "--python",
                    _PYTHON,
                    *tools.pins,
                ]
            )
        commands.extend(
            [
                check,
                inspect,
                [
                    _PYTHON,
                    "-I",
                    "-m",
                    "pytest",
                    "-q",
                    "--assert=plain",
                    "--disable-plugin-autoload",
                    "-p",
                    "pytest_asyncio.plugin",
                    "--junitxml=cases.xml",
                    *row.tests,
                ],
            ]
        )
    return commands


class _Start(BaseModel):
    evaluated_at: datetime


def _commands(folder: Path, *, row: InstallationRow, artifact: str, inventory: Inventory) -> None:
    commands = TypeAdapter(list[list[str]]).validate_json((folder / "commands.json").read_bytes())
    tools = HarnessTools.expected(row=row, inventory=inventory)
    started = _Start.model_validate_json((folder / "ages.json").read_bytes()).evaluated_at
    if commands != expected_commands(
        row=row, artifact=artifact, inventory=inventory, tools=tools, started=started
    ):
        raise ValueError("Missing or incorrect installation command sequence")
    if (
        row.tests
        and HarnessTools.model_validate_json((folder / "harness.json").read_bytes()) != tools
    ):
        raise ValueError("Inconsistent test harness inventory")
    # The observer starts immediately after the pristine inventory capture.
    expected_tags = [
        process_tag(cmd[1:], site=inventory.site) for cmd in commands[7:] if cmd[0] == _PYTHON
    ]
    check_isolation(
        folder / "isolation.txt",
        expected=expected_tags,
        children=child_tags(row, site=inventory.site),
    )
    _, expected = inventory.compare(row=row)
    diff = TypeAdapter(dict[str, tuple[str | None, str | None]]).validate_json(
        (folder / "lock-diff.json").read_bytes()
    )
    if diff != expected:
        raise ValueError("Inconsistent lock comparison")


def check_installation(
    folder: Path, *, inventory: Inventory, row: InstallationRow, artifact: str
) -> None:
    """Compare raw consumer outputs even when the summary and digests agree."""
    site = inventory.site
    origins = TypeAdapter(dict[str, str]).validate_json((folder / "origins.json").read_bytes())
    modules = {name for e in row.extras if (name := CHECKS[e].module)}
    if "ontology" in row.extras:
        modules.add("pyshacl")
    if (
        origins.keys() != modules | {"domain_kernel"}
        or origins["domain_kernel"] != str(site / "domain_kernel")
        or any(origins[name] != str(site / name / "__init__.py") for name in modules)
        or any(p.location != str(site) for p in inventory.packages)
    ):
        raise ValueError("Unexpected installation origin")
    if (
        not row.extras
        and tuple((folder / "quickstart.txt").read_text().splitlines()) != _QUICKSTART
    ):
        raise ValueError("Incorrect quickstart output")
    frozen = (folder / "freeze.txt").read_text().splitlines()
    expected = {
        f"{name}=={p.version}" for name, p in inventory.indexed.items() if name != "domain-kernel"
    }
    expected.add(f"domain-kernel @ file://<workspace>/{artifact}")
    if len(frozen) != len(expected) or set(frozen) != expected:
        raise ValueError("Frozen packages do not match the inventory")
    if (
        "All installed packages are compatible"
        not in (folder / "check.txt").read_text().splitlines()
    ):
        raise ValueError("Missing pip check success")
    _commands(folder, row=row, artifact=artifact, inventory=inventory)
