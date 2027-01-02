from __future__ import annotations

import hashlib
import json
import re
import shutil
import sys
import tomllib
import xml.etree.ElementTree as ET
from datetime import UTC, datetime, timedelta
from importlib.metadata import version as installed_version
from typing import TYPE_CHECKING
from unittest.mock import patch

import pytest
import yaml
from hypothesis import given
from hypothesis import strategies as st
from pydantic import BaseModel, Field, TypeAdapter

from development.consumer_install import audit, runner
from development.consumer_install.audit import AdvisoryAudit
from development.consumer_install.harness import Harness, check_java
from development.consumer_install.installation_evidence import child_tags, expected_commands
from development.consumer_install.installer import IndependentInstaller
from development.consumer_install.inventory import Inventory, ResolverLog, Selection
from development.consumer_install.matrix import (
    EXTRAS,
    PYTHONS,
    ROOT,
    UV_VERSION,
    ConsumerMatrix,
    InstallationRow,
    project_metadata,
)
from development.consumer_install.measurements import measurements
from development.consumer_install.observer import process_tag
from development.consumer_install.policy import DependencyPolicy, Distribution
from development.consumer_install.report import (
    RowResult,
    evidence_files,
    observations,
    parse_cases,
    reconcile,
    required,
    save,
)
from development.consumer_install.scenarios import (
    ControlReport,
    control_ids,
    installed_cases,
    require_exact,
)
from development.consumer_install.tools import HarnessTools
from development.package_profiles import CHECKS

if TYPE_CHECKING:
    from pathlib import Path

_ROWS, _SINGLES, _PAIR = 17, 11, 2


def test_independent_rows_cover_the_approved_combinations() -> None:
    rows = ConsumerMatrix.rows()
    singles = {r.name for r in rows if len(r.extras) == 1}
    assert len(rows) == len({row.name for row in rows}) == _ROWS
    assert len(singles) == _SINGLES
    assert {row.name for row in rows if row.source} == {"core-sdist"}
    assert {row.extras for row in rows if len(row.extras) == _PAIR} == {
        ("documents", ext) for ext in ("documents-specialty", "documents-media", "inference")
    }
    assert {row.extras for row in rows if len(row.extras) == 1} == {(s,) for s in singles}
    assert set(rows[-1].extras) == singles
    with pytest.raises(ValueError, match="extra"):
        ConsumerMatrix.check_extras(declared=singles - {"matching"})


@pytest.mark.parametrize("role", ["direct", "transitive", "build"])
@pytest.mark.parametrize(
    ("seconds", "allowed"), [(604799, False), (604800, True), (604801, True), (None, False)]
)
def test_age_decision_is_inclusive_and_requires_a_timestamp(
    role: str, seconds: int | None, *, allowed: bool
) -> None:
    clock = datetime(2026, 12, 26, 12, tzinfo=UTC)
    age = None if seconds is None else clock - timedelta(seconds=seconds)
    assert DependencyPolicy.eligible(uploaded_at=age, evaluated_at=clock, role=role) is allowed


def _distribution(name: str, version: str, *edges: str) -> Distribution:
    return Distribution(
        name=name, version=version, location="/site", extras=("adapter",), requires=edges
    )


def test_validate_nested_extra_before_comparing_permitted_drift() -> None:
    packages = {
        "domain-kernel": _distribution(
            "domain-kernel", "1", "direct[adapter]>=1 ; extra == 'adapter'"
        ),
        "direct": _distribution(
            "direct", "2", "leaf<3 ; extra == 'adapter'", "absent ; python_version < '3.10'"
        ),
        "leaf": _distribution("leaf", "2"),
    }
    env = {"python_version": "3.14"}
    broken = {**packages, "leaf": _distribution("leaf", "3")}
    with pytest.raises(ValueError, match=r"direct: leaf<3"):
        _ = DependencyPolicy.closure(packages=broken, extras=("adapter",), environment=env)
    assert DependencyPolicy.closure(packages=packages, extras=("adapter",), environment=env) == {
        "direct"
    }
    assert DependencyPolicy.compare(
        packages=packages, locked="direct==1\nleaf==2", environment=env
    ) == {"direct": ("1", "2")}


@pytest.mark.parametrize("optional", [True, False])
def test_audit_actual_inventory_including_paginated_results(
    monkeypatch: pytest.MonkeyPatch, *, optional: bool
) -> None:
    replies = iter(
        [
            b'{"results":[{},{"next_page_token":"next"}]}',
            b'{"results":[{"vulns":[{"id":"GHSA-control","modified":"2026-01-01"}]}]}',
        ]
        if optional
        else [b'{"results":[{}]}']
    )
    queries: list[bytes] = []

    def fetch(*, host: str, path: str, data: bytes | None = None) -> bytes:
        assert host == "api.osv.dev"
        assert path == "/v1/querybatch"
        assert data
        queries.append(data)
        return next(replies)

    monkeypatch.setattr(audit, "fetch_metadata", fetch)
    names = ("core", "optional") if optional else ("core",)
    items = tuple(
        Selection(name=name, version="1", role="direct", filename=name + ".whl") for name in names
    )
    results = AdvisoryAudit.check(selections=items)
    assert results["core==1"] == []
    assert any(results.values()) is optional
    if optional:
        assert results["optional==1"] == ["GHSA-control"]
        assert b'"page_token": "next"' in queries[-1]
    replies = iter([b'{"results":[]}'])
    with pytest.raises(ValueError, match="shorter"):
        _ = AdvisoryAudit.check(selections=items)


@pytest.mark.parametrize(
    "reply",
    [
        b'{"results":[{"error":"unavailable"}]}',
        b'{"results":[{"warnings":["blocked"]}]}',
        b'{"results":[{}],"error":"partial"}',
    ],
    ids=("error", "warning", "partial"),
)
def test_unrecognized_advisory_response(reply: bytes) -> None:
    item = Selection(name="sample", version="1", role="direct", filename="sample.whl")
    with (
        patch.object(audit, "fetch_metadata", return_value=reply),
        pytest.raises(ValueError, match="extra_forbidden"),
    ):
        _ = AdvisoryAudit.check(selections=(item,))


def test_registry_timeout_retries_the_exact_file_and_keeps_the_cooldown() -> None:
    item = Selection(name="sample", version="1", role="direct", filename="sample.whl")
    reply = (
        b'{"urls":[{"filename":"sample.whl","digests":{"sha256":"abc"},'
        b'"upload_time_iso_8601":"2026-12-01T00:00:00Z"}]}'
    )
    with patch.object(audit, "fetch_metadata", side_effect=[TimeoutError(), reply]) as fetch:
        files = AdvisoryAudit.registry((item,))
    assert fetch.call_count == _PAIR
    for request in fetch.call_args_list:
        assert request.kwargs == {"host": "pypi.org", "path": "/pypi/sample/1/json"}
    ages = AdvisoryAudit.ages(
        selections=(item,),
        files=files,
        clock=datetime(2026, 12, 7, tzinfo=UTC),
        profile="core-wheel",
        now=_START,
    )
    assert ages[0]["eligible"] is False


def test_registry_failure_still_blocks_verification() -> None:
    item = Selection(name="sample", version="1", role="direct", filename="sample.whl")
    with (
        patch.object(audit, "fetch_metadata", side_effect=TimeoutError()) as fetch,
        pytest.raises(TimeoutError),
    ):
        _ = AdvisoryAudit.registry((item,))
    assert fetch.call_count == _PAIR
    with (
        patch.object(audit, "fetch_metadata", side_effect=OSError("HTTP 403")) as denied,
        pytest.raises(OSError, match="HTTP 403"),
    ):
        _ = AdvisoryAudit.registry((item,))
    assert denied.call_count == 1
    with (
        patch.object(audit, "fetch_metadata", side_effect=[TimeoutError(), b'{"urls":[]}']),
        pytest.raises(ValueError, match="Unverified PyPI file"),
    ):
        _ = AdvisoryAudit.registry((item,))


def _fake_suite(folder: Path, row: InstallationRow, python: str = "3.13") -> None:
    suite = ET.Element("testsuite")
    details = ET.SubElement(suite, "properties")
    for identity, field in {
        "python": python + ".12",
        "profile": row.name,
        "revision": "revision",
        "install": f"/work/.venv/lib/python{python}/site-packages",
        "wheel": _DIGESTS["sdk.whl"],
    }.items():
        _ = ET.SubElement(details, "property", name="dk." + identity, value=field)
    for module, case in sorted(installed_cases(row)):
        test_case = ET.SubElement(suite, "testcase", classname=module, name=case)
        properties = ET.SubElement(test_case, "properties")
        for prop, payload in measurements(case):
            digests = {"before": "a" * 64, "after": "a" * 64} if prop == "checkpoint" else {}
            value = json.dumps({**payload, **digests})
            _ = ET.SubElement(properties, "property", name="measured." + prop, value=value)
        for key in observations(case):
            _ = ET.SubElement(properties, "property", name="observed." + key, value="PASSED")
    ET.ElementTree(suite).write(folder / "cases.xml")
    save(folder / "cases.json", parse_cases(path=folder / "cases.xml", row=row))


_DIGESTS = {"sdk.whl": "a" * 64, "sdk.tar.gz": "b" * 64}


def _policy_evidence(folder: Path, *, python: str, artifact: str, row: InstallationRow) -> None:
    version = installed_version("domain-kernel")
    site = f"/work/.venv/lib/python{python}/site-packages"
    packages = [
        {**_distribution("domain-kernel", version, "direct>=1").model_dump(), "extras": EXTRAS},
        _distribution("direct", "1").model_dump(),
    ]
    affected = "documents" in row.extras or "documents-specialty" in row.extras
    if affected:
        packages[1] = _distribution("direct", "1", "pillow>=10").model_dump()
        packages.append(_distribution("pillow", "13.1.0").model_dump())
    for dist in packages:
        dist["location"] = site
    save(
        folder / "inventory.json",
        {
            "packages": packages,
            "python": f"{python}.12",
            "platform": "linux",
            "system": "Linux",
            "machine": "x86_64",
            "implementation": "CPython",
            "site": site,
            "url": json.dumps({"url": f"file:///work/{artifact}"}),
        },
    )
    source = artifact.endswith(".tar.gz")
    extras = f"[{','.join(row.extras)}]" if row.extras else ""
    target = f"file://<workspace>/{artifact}"
    events = [
        f"DEBUG uv {UV_VERSION} (controlled)",
        "DEBUG Checking for Python interpreter at path `.venv/bin/python`",
        f"DEBUG Using Python {python}.12 environment at: .venv",
        f"DEBUG At least one requirement is not satisfied: domain-kernel{extras} @ {target}",
        f"DEBUG Solving with installed Python version: {python}.12",
        "DEBUG Solving with exclude-newer: global: 2026-01-01T00:00:00Z",
        "DEBUG Selecting: direct==1 [compatible] (direct.whl)",
    ]
    selected = _PILLOW if python == "3.13" else _PILLOW314
    registry = _FILE if python == "3.13" else _FILE314
    if affected:
        events[5] = (
            "DEBUG Solving with exclude-newer: global: 2026-12-26T10:00:00Z"
            ", pillow: 2027-01-02T09:49:29.431Z"
        )
        events.extend(
            (
                "DEBUG Selecting: pillow==13.0.0 [compatible] (pillow-13.0.0-py3-none-any.whl)",
                f"{_GET}pillow-13.0.0-py3-none-any.whl",
                f"DEBUG Selecting: pillow==13.1.0 [compatible] ({selected.filename})",
                f"{_GET}{selected.filename}.metadata",
                f"Resolved {len(packages)} packages in 1ms",
                "DEBUG Identified uncached distribution: pillow==13.1.0",
                f"{_GET}{selected.filename}",
                f"Prepared {len(packages)} packages in 1ms",
            )
        )
    if source:
        events.extend(
            (
                "DEBUG Performing direct build for domain-kernel @ file://<workspace>/sdk.tar.gz",
                "DEBUG Built `domain-kernel @ file://<workspace>/sdk.tar.gz` into `sdk.whl`",
            )
        )
    events.extend(
        (
            f"Installed {len(packages)} packages in 1ms",
            *([" + pillow==13.1.0"] if affected else []),
            " + direct==1",
            f" + domain-kernel=={version} (from {target})",
        )
    )
    _ = (folder / "resolver.log").write_text("\n".join([*events, "DK build environments {}"]))
    save(folder / "build.json", {"registry": [], "sdk_builtin_uv_backend": source})
    clock = _START if affected else datetime(2026, 1, 8, tzinfo=UTC)
    direct = Selection(name="direct", version="1", role="direct", filename="direct.whl")
    file = audit.RegistryFile(
        filename="direct.whl",
        upload_time_iso_8601=datetime(2026, 1, 1, tzinfo=UTC),
        digests={"sha256": "c" * 64},
    )
    selections = (direct, selected) if affected else (direct,)
    files = (file, registry) if affected else (file,)
    ages = AdvisoryAudit.ages(
        selections=selections, files=files, clock=clock, profile=row.name, now=clock
    )
    save(folder / "ages.json", {"evaluated_at": clock.isoformat(), "files": ages})
    save(folder / "registry.json", [f.model_dump(mode="json") for f in files])
    save(
        folder / "audit.json",
        {
            "queried_at": clock.isoformat(),
            "osv": {f"{s.name}=={s.version}": list[str]() for s in selections},
        },
    )


def _install_evidence(folder: Path, *, row: InstallationRow, artifact: str, python: str) -> None:
    site = f"/work/.venv/lib/python{python}/site-packages"
    origins = {"domain_kernel": site + "/domain_kernel"}
    for extra in row.extras:
        if module := CHECKS[extra].module:
            origins[module] = f"{site}/{module}/__init__.py"
    if "ontology" in row.extras:
        origins["pyshacl"] = site + "/pyshacl/__init__.py"
    save(folder / "origins.json", origins)
    affected = "documents" in row.extras or "documents-specialty" in row.extras
    _ = (folder / "freeze.txt").write_text(
        f"domain-kernel @ file://<workspace>/{artifact}\ndirect==1\n"
        + ("pillow==13.1.0\n" if affected else "")
    )
    _ = (folder / "check.txt").write_text("All installed packages are compatible\n")
    inventory = Inventory.model_validate_json((folder / "inventory.json").read_bytes())
    _, diff = inventory.compare(row=row)
    save(folder / "lock-diff.json", diff)
    tools = HarnessTools.expected(row=row, inventory=inventory)
    if row.tests:
        save(folder / "harness.json", tools.model_dump())
    steps = expected_commands(
        row=row,
        artifact=artifact,
        inventory=inventory,
        tools=tools,
        started=_START if affected else datetime(2026, 1, 8, tzinfo=UTC),
    )
    tags = [
        process_tag(step[1:], site=inventory.site)
        for step in steps[7:]
        if step[0].endswith("/python")
    ]
    tags.extend(child_tags(row, site=inventory.site))
    _ = (folder / "isolation.txt").write_text(
        "".join(
            f"started {pid}:{tag}\nfinished {pid}:{tag}\n" for pid, tag in enumerate(tags, start=1)
        )
    )
    if not row.extras:
        _ = (folder / "quickstart.txt").write_text(
            """Received version: 1.0.0
Reviewed concept: recruitment-ai-system
Recorded publisher: demo:reviewer
Purpose maximum: 2
Received version: 1.1.0
Reviewed concept: recruitment-ai-system
Recorded publisher: demo:reviewer
Purpose maximum: 3
"""
        )
    save(folder / "commands.json", steps)


@pytest.mark.parametrize(
    ("case", "measurement", "key", "changed"),
    [
        ("test_coverage_resume", "interruption", "resumed", None),
        ("test_handlers[ordinary]", "execution", "handlers", ["edges"]),
        ("test_changed_request[context]", "checkpoint", "scripted_sends", ["extract"]),
        ("test_predictor_recovery_and_resumption", "intermediate", "predictor", ["predict"]),
        ("test_changed_request[context]", "checkpoint", "diagnostic", None),
        ("test_routing[primary-and-two]", "profile", "verify", ["verify"]),
        ("test_completed_in_fresh_processes[lookup]", "checkpoint", "attempts", ["model"]),
        ("test_offline_decisions", "disabled", "attempts", ["decisions"]),
    ],
    ids=("resume", "handlers", "send", "predict", "diagnostic", "override", "fresh", "decision"),
)
def test_inconsistent_measurement(
    tmp_path: Path, case: str, measurement: str, key: str, changed: list[str] | None
) -> None:
    row = next(r for r in ConsumerMatrix.rows() if r.name == "combined")
    _fake_suite(tmp_path, row)
    path = tmp_path / "cases.xml"
    tree = ET.parse(path)  # noqa: S314 - synthetic test cases
    test = next(t for t in tree.iter("testcase") if t.attrib["name"] == case)
    prop = next(
        item
        for item in test.iter("property")
        if item.attrib["name"] == "measured." + measurement
        and (key != "diagnostic" or json.loads(item.attrib["value"])["diagnostic"])
    )
    original = prop.attrib["value"]
    data = TypeAdapter(dict[str, object]).validate_json(original)
    if changed is None:
        del data[key]
    else:
        data[key] = changed
    prop.set("value", json.dumps(data))
    tree.write(path)
    with pytest.raises(ValueError, match="Incorrect measurement"):
        _ = parse_cases(row=row, path=path)
    prop.set("value", original)
    tree.write(path)
    _ = parse_cases(row=row, path=path)


@pytest.mark.parametrize(
    ("file", "content", "error"),
    [
        ("origins.json", '{"domain_kernel": "/checkout/src/domain_kernel"}', "origin"),
        ("quickstart.txt", "", "quickstart"),
        ("commands.json", "[]", "command"),
        ("freeze.txt", "direct==1", "Frozen"),
        ("check.txt", "not checked", "pip check"),
    ],
    ids=("origin", "quickstart", "command", "freeze", "check"),
)
def test_invalid_core_observation(tmp_path: Path, file: str, content: str, error: str) -> None:
    _reports(tmp_path)
    folder = tmp_path / "3.13/core-wheel"
    result = RowResult.model_validate_json((folder / "result.json").read_bytes())
    raw = folder / file
    original = raw.read_bytes()
    _ = raw.write_text(content)
    result.evidence[file] = hashlib.sha256(raw.read_bytes()).hexdigest()
    save(folder / "result.json", result.model_dump())
    with pytest.raises(ValueError, match=error):
        _check_reports(tmp_path)
    _ = raw.write_bytes(original)
    result.evidence[file] = hashlib.sha256(original).hexdigest()
    save(folder / "result.json", result.model_dump())
    _check_reports(tmp_path)


def _check_reports(root: Path) -> None:
    """Verify the two-package sample against its independent project declaration."""
    project = project_metadata().model_copy(
        update={"dependencies": ["direct>=1"], "extras": {name: [] for name in EXTRAS}}
    )
    with patch("development.consumer_install.inventory.project_metadata", return_value=project):
        reconcile(reports=root, digests=_DIGESTS, source="revision")


def _reports(root: Path) -> None:
    for row in ConsumerMatrix.rows():
        for python in PYTHONS:
            folder = root / python / row.name
            folder.mkdir(parents=True)
            save(
                folder.parent / "controls.json",
                ControlReport(
                    python=python, revision="revision", passed=tuple(control_ids())
                ).model_dump(),
            )
            probes = {
                "isolation.txt": "started\nfinished\n",
                "specialty.txt": (
                    "Refused missing documents-specialty\n"
                    "Reopened synthetic ODT evidence with odfdo"
                ),
                "media.txt": (
                    "Refused missing Whisper checkpoint\n"
                    "Refused missing ffmpeg\n"
                    "Decoded [16000] samples and reopened scripted transcript evidence"
                ),
            }
            for name in evidence_files(row):
                _ = (folder / name).write_text(probes.get(name, "observation"))
            artifact = "sdk.tar.gz" if row.source else "sdk.whl"
            _policy_evidence(folder, python=python, artifact=artifact, row=row)
            _install_evidence(folder, row=row, artifact=artifact, python=python)
            if row.tests:
                save(
                    folder / "pristine.json",
                    [e for e in row.extras if not e.startswith("documents-")],
                )
                _fake_suite(folder, row, python)
            result = RowResult(
                revision="revision",
                python=python,
                profile=row.name,
                extras=row.extras,
                artifact=artifact,
                digests=_DIGESTS,
                system="Linux",
                resolver=f"uv {UV_VERSION}",
                checks=dict.fromkeys(required(row), "PASSED"),
                evidence={
                    p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in folder.iterdir()
                },
            )
            save(folder / "result.json", result.model_dump())


@pytest.mark.parametrize(
    "change",
    [
        "other-python",
        "other-revision",
        "other-install",
        "other-wheel",
        "other-profile",
        "empty-lock",
        "empty-harness",
        "unprotected",
        "no-hash",
        "wrong-hash",
        "test-tools-first",
        "no-create",
        "no-seed",
        "unobserved",
        "unpaired",
        "other-observer",
    ],
)
def test_inconsistent_installation_report(tmp_path: Path, change: str) -> None:
    _reports(tmp_path)
    folder = tmp_path / "3.13/inference"
    result = RowResult.model_validate_json((folder / "result.json").read_bytes())
    file, data = _altered_observation(folder, change)
    _check_alteration(tmp_path=tmp_path, file=file, result=result, data=data, change=change)


def _altered_observation(folder: Path, change: str) -> tuple[Path, bytes]:
    match change:
        case "other-python":
            file = folder / "cases.xml"
            data = (folder.parents[1] / "3.14/inference/cases.xml").read_bytes()
        case "other-revision" | "other-install" | "other-wheel" | "other-profile":
            file = folder / "cases.xml"
            field = change.removeprefix("other-")
            suite = ET.parse(file)  # noqa: S314 - local synthetic XML
            prop = suite.find(f".//properties/property[@name='dk.{field}']")
            assert prop is not None
            prop.set("value", "other")
            data = ET.tostring(suite.getroot())
        case "empty-lock" | "empty-harness":
            file = folder / ("lock-diff.json" if change == "empty-lock" else "harness.json")
            data = b""
        case "unprotected":
            file = folder / "harness.json"
            data = re.sub(rb'"protected": \[[^]]*\]', b'"protected": []', file.read_bytes())
        case "no-hash" | "wrong-hash":
            file = folder / "ages.json"
            data = re.sub(
                rb'"registry_sha256": "[a-f0-9]{64}",',
                b"" if change == "no-hash" else b'"registry_sha256": "' + b"f" * 64 + b'",',
                file.read_bytes(),
            )
        case "test-tools-first" | "no-create" | "no-seed":
            file = folder / "commands.json"
            steps = TypeAdapter(list[list[str]]).validate_json(file.read_bytes())
            if change == "test-tools-first":
                tools = [cmd for cmd in steps if "--no-deps" in cmd]
                steps = [*tools, *(cmd for cmd in steps if cmd not in tools)]
            else:
                token = "venv" if change == "no-create" else "-c"
                steps = [cmd for cmd in steps if token not in cmd]
            data = json.dumps(steps).encode()
        case "other-observer":
            file = folder / "isolation.txt"
            data = (folder.parents[1] / "3.14/inference/isolation.txt").read_bytes()
        case "unobserved" | "unpaired":
            file = folder / "isolation.txt"
            data = (
                b"started\nfinished\n"
                if change == "unobserved"
                else b"".join(file.read_bytes().splitlines(keepends=True)[2:])
            )
        case _:
            raise AssertionError(change)
    return file, data


def _check_alteration(
    *, tmp_path: Path, file: Path, result: RowResult, data: bytes, change: str
) -> None:
    folder = file.parent
    original = file.read_bytes()
    assert data != original
    _ = file.write_bytes(data)
    result.evidence[file.name] = hashlib.sha256(data).hexdigest()
    save(folder / "result.json", result.model_dump())
    reason = {
        "empty-lock": "Invalid JSON",
        "empty-harness": "Invalid JSON",
        "unprotected": "harness inventory",
        "no-hash": "registry_sha256",
        "wrong-hash": "Registry file",
        "test-tools-first": "command sequence",
        "no-create": "command sequence",
        "no-seed": "command sequence",
        "unobserved": "Failed isolation",
        "unpaired": "Failed isolation",
        "other-observer": "Failed isolation",
    }.get(change, "installed test suite identity")
    with pytest.raises(ValueError, match=reason):
        _check_reports(tmp_path)
    _ = file.write_bytes(original)
    result.evidence[file.name] = hashlib.sha256(original).hexdigest()
    save(folder / "result.json", result.model_dump())
    _check_reports(tmp_path)


@pytest.mark.parametrize(
    "change",
    [
        "other-profile",
        "source-in-wheel",
        "truncated",
        "uv-version",
        "python-version",
        "cutoff",
        "sdk-version",
        "sdk-extras",
        "sdk-receipt",
        "dependency-receipt",
        "missing-receipt",
        "extra-receipt",
        "wrong-count",
        "sdk-requirements",
        "duplicate-request",
    ],
)
def test_resolver_identity(tmp_path: Path, change: str) -> None:
    _reports(tmp_path)
    root = tmp_path / "3.13"
    folder = root / "core-wheel"
    result = RowResult.model_validate_json((folder / "result.json").read_bytes())
    original = {name: (folder / name).read_bytes() for name in result.evidence}
    log = (folder / "resolver.log").read_text()
    inventory = Inventory.model_validate_json(original["inventory.json"])
    sdk, direct = inventory.packages
    replacements = {
        "uv-version": (f"uv {UV_VERSION}", "uv 0.13.7"),
        "python-version": ("Using Python 3.13.12", "Using Python 3.14.3"),
        "cutoff": ("2026-01-01", "2026-01-02"),
        "sdk-receipt": (f" + domain-kernel=={sdk.version}", " + domain-kernel==4.5.6"),
        "dependency-receipt": (" + direct==1", " + direct==2"),
        "missing-receipt": (" + direct==1", ""),
        "extra-receipt": (" + direct==1", " + direct==1\n + langgraph==1"),
        "wrong-count": ("Installed 2 packages", "Installed 42 packages"),
    }
    match change:
        case "other-profile":
            log = (root / "discovery-workflow/resolver.log").read_text()
        case "source-in-wheel":
            log = (root / "core-sdist/resolver.log").read_text()
            _ = shutil.copyfile(root / "core-sdist/build.json", folder / "build.json")
        case "truncated":
            log = "\n".join(
                line for line in log.splitlines() if "Selecting:" in line or "DK build" in line
            )
        case "sdk-version":
            inventory.packages = (sdk.model_copy(update={"version": "4.5.6"}), direct)
        case "sdk-extras":
            inventory.packages = (sdk.model_copy(update={"extras": EXTRAS[1:]}), direct)
        case "sdk-requirements":
            inventory.packages = (sdk.model_copy(update={"requires": ("direct",)}), direct)
        case "duplicate-request":
            log += "\n" + next(line for line in log.splitlines() if "not satisfied" in line)
        case _:
            log = log.replace(*replacements[change])
    _ = (folder / "resolver.log").write_text(log)
    save(folder / "inventory.json", inventory.model_dump(mode="json"))
    for name in ("inventory.json", "resolver.log", "build.json"):
        result.evidence[name] = hashlib.sha256((folder / name).read_bytes()).hexdigest()
    save(folder / "result.json", result.model_dump())
    with pytest.raises(ValueError, match=r"resolver|SDK metadata"):
        _check_reports(tmp_path)
    for name, payload in original.items():
        _ = (folder / name).write_bytes(payload)
        result.evidence[name] = hashlib.sha256(payload).hexdigest()
    save(folder / "result.json", result.model_dump())
    _check_reports(tmp_path)


def test_diagnostic_reason_and_action(tmp_path: Path) -> None:
    row = next(r for r in ConsumerMatrix.rows() if r.name == "discovery-workflow")
    _fake_suite(tmp_path, row)
    path = tmp_path / "cases.xml"
    raw = path.read_text()
    reason = "Offline recovery requires fresh inference"
    remedy = "Supply a completed checkpoint or authorize ordinary resumption"
    actual = f"{reason}. {remedy}."
    assert actual in raw
    for changed in (f"{reason}! {remedy}!", f"{reason} — {remedy}", f"{reason} {remedy}"):
        _ = path.write_text(raw.replace(actual, changed))
        _ = parse_cases(row=row, path=path)
    for changed in (reason, remedy, f"{reason}. Call a provider.", f"Not {reason}. {remedy}."):
        _ = path.write_text(raw.replace(actual, changed))
        with pytest.raises(ValueError, match="Incorrect measurement"):
            _ = parse_cases(row=row, path=path)


def test_complete_and_missing_installations(tmp_path: Path) -> None:
    _reports(tmp_path)
    _check_reports(tmp_path)
    (tmp_path / "3.14/postgres/result.json").unlink()
    with pytest.raises(ValueError, match=r"Missing mandatory installation.*3\.14.*postgres"):
        _check_reports(tmp_path)


@pytest.mark.parametrize(
    ("damage", "reason"),
    [
        ("removed", "mandatory observation"),
        ("finding", "mandatory observation"),
        ("foreign", "identity"),
        ("platform", "Linux reports"),
        ("hidden finding", "Unresolved dependency finding"),
        ("case", "scenario report"),
        ("tamper", "digest mismatch"),
        ("duplicate", "Duplicate"),
        ("missing file", "mandatory evidence"),
    ],
)
def test_no_cross_row_credit(tmp_path: Path, damage: str, reason: str) -> None:
    _reports(tmp_path)
    folder = tmp_path / "3.13/inference"
    result = RowResult.model_validate_json((folder / "result.json").read_bytes())
    match damage:
        case "removed":
            del result.checks["age"]
        case "finding":
            result.checks["advisories"] = "FAILED"
        case "hidden finding":
            save(
                folder / "audit.json",
                {"queried_at": "2026-01-08T00:00:00Z", "osv": {"direct==1": ["GHSA-control"]}},
            )
            result.evidence["audit.json"] = hashlib.sha256(
                (folder / "audit.json").read_bytes()
            ).hexdigest()
        case "platform":
            result.system = "Darwin"
        case "foreign":
            result.revision = "other"
        case "case":
            save(folder / "cases.json", {})
            result.evidence["cases.json"] = hashlib.sha256(
                (folder / "cases.json").read_bytes()
            ).hexdigest()
        case "tamper":
            _ = (folder / "ages.json").write_text("different")
        case "duplicate":
            _ = shutil.copytree(folder, tmp_path / "copy")
        case "missing file":
            del result.evidence["audit.json"]
        case _:
            raise AssertionError(damage)
    save(folder / "result.json", result.model_dump())
    with pytest.raises(ValueError, match=reason):
        _check_reports(tmp_path)


@pytest.mark.parametrize("damage", ["wrong interpreter", "wrong system", "wrong artifact"])
def test_summary_must_match_raw_inventory(tmp_path: Path, damage: str) -> None:
    _reports(tmp_path)
    folder = tmp_path / "3.13/inference"
    result = RowResult.model_validate_json((folder / "result.json").read_bytes())
    path = folder / "inventory.json"
    inventory = Inventory.model_validate_json(path.read_bytes())
    if damage == "wrong interpreter":
        inventory.python = "3.14.3"
    elif damage == "wrong system":
        inventory.system = "Darwin"
    else:
        inventory.url = json.dumps({"url": "file:///sdk.tar.gz"})
    save(path, inventory.model_dump(mode="json"))
    result.evidence[path.name] = hashlib.sha256(path.read_bytes()).hexdigest()
    save(folder / "result.json", result.model_dump())
    with pytest.raises(ValueError, match="inventory identity"):
        _check_reports(tmp_path)


def test_missing_route_observation_blocks_a_passing_test(tmp_path: Path) -> None:
    row = next(row for row in ConsumerMatrix.rows() if row.name == "documents+inference")
    _fake_suite(tmp_path, row)
    xml = tmp_path / "cases.xml"
    _ = xml.write_text(xml.read_text().replace("observed.order", "unrelated"))
    with pytest.raises(ValueError, match=r"Missing discovery observation: test_predictor"):
        _ = parse_cases(row=row, path=xml)


class _Step(BaseModel):
    uses: str | None = None


class _Job(_Step):
    steps: tuple[_Step, ...] = ()


class _Workflow(BaseModel):
    jobs: dict[str, _Job]
    env: dict[str, str] = Field(default_factory=dict)


def test_independent_installer_uses_the_bundled_build_backend() -> None:
    """Source receipts require a direct build with the same uv version as the backend."""
    project = tomllib.loads((ROOT / "pyproject.toml").read_text())
    tools = tomllib.loads((ROOT / "mise.toml").read_text())
    path = ROOT / ".github/workflows/ci.yml"
    workflow = _Workflow.model_validate(yaml.safe_load(path.read_text()))
    assert project["build-system"]["requires"] == [f"uv_build=={UV_VERSION}"]
    assert tools["tools"]["uv"] == UV_VERSION
    assert workflow.env["UV_VERSION"] == UV_VERSION


def _check_pins(path: Path) -> None:
    config = _Workflow.model_validate(yaml.safe_load(path.read_text()))
    for job in config.jobs.values():
        for step in (job, *job.steps):
            if (
                (ref := step.uses)
                and not ref.startswith("./")
                and not re.fullmatch(r"[^@]+@[0-9a-f]{40}", ref)
            ):
                msg = f"Unpinned action {ref} in {path.name}"
                raise ValueError(msg)


def test_require_full_commit_even_if_the_lock_is_updated(tmp_path: Path) -> None:
    for source in (ROOT / ".github/workflows").iterdir():
        if source.suffix in {".yml", ".yaml"}:
            _check_pins(source)
    copied = tmp_path / "ci.yml"
    original = (ROOT / ".github/workflows/ci.yml").read_text()
    _ = copied.write_text(re.sub(r"actions/checkout@[0-9a-f]{40}", "actions/checkout@v7", original))
    with pytest.raises(ValueError, match="Unpinned action actions/checkout@v7"):
        _check_pins(copied)
    _ = copied.write_text(original)
    _check_pins(copied)


def test_java_bundled_below_a_package_is_rejected(tmp_path: Path) -> None:
    jvm = tmp_path / "unrelated" / "runtime" / "libjvm.so"
    jvm.parent.mkdir(parents=True)
    check_java(tmp_path)
    jvm.touch()
    with pytest.raises(ValueError, match="Bundled Java"):
        check_java(tmp_path)


@pytest.mark.parametrize("with_other", [False, True])
def test_whole_build_phase_required(*, with_other: bool) -> None:
    def source(name: str) -> str:
        return (
            f"DEBUG Selecting: {name}==1 [compatible] ({name}.tar.gz)\n"
            f"DEBUG Creating build environment for: {name}==1\n"
            "DEBUG Resolving build requirements\n"
            "DEBUG Selecting: builder==1 [compatible] (builder.whl)\n"
            f"DEBUG Installing `builder==1` in `cache/builds-v0/{name}`\n"
            "DEBUG Installing build requirement: builder==1\n"
            "DEBUG Creating PEP 517 build environment\n"
            f"DEBUG Built `{name}==1` into `{name}.whl`\n"
        )

    log = source("whisper")
    runtime = {"whisper": "1"}
    if with_other:
        log += source("logging")
        runtime["logging"] = "1"
    log += (
        "DK build environments "
        + json.dumps({f"cache/builds-v0/{name}": ["builder==1"] for name in runtime})
        + "\n"
    )
    partial = re.sub(
        r"DEBUG Resolving build requirements.*?DEBUG Installing build requirement: builder==1\n",
        "",
        log,
        count=1,
        flags=re.DOTALL,
    )
    with pytest.raises(ValueError, match="Incomplete isolated build"):
        _ = ResolverLog.selections(log=partial, runtime=runtime, direct=set(runtime))
    selected = ResolverLog.selections(log=log, runtime=runtime, direct=set(runtime))
    assert [s.name for s in selected if s.role == "build"] == ["builder"]


@pytest.mark.parametrize("field", ["python", "revision", "missing", "duplicate"])
def test_control_source_must_match_export(tmp_path: Path, field: str) -> None:
    suite = ET.Element("testsuite")
    properties = ET.SubElement(suite, "properties")
    current = f"{sys.version_info.major}.{sys.version_info.minor}"
    other = next(v for v in PYTHONS if v != current)
    if field != "missing":
        _ = ET.SubElement(
            properties, "property", name="dk.python", value=other if field == "python" else current
        )
        _ = ET.SubElement(
            properties,
            "property",
            name="dk.revision",
            value="other" if field == "revision" else "revision",
        )
    if field == "duplicate":
        _ = ET.SubElement(properties, "property", name="dk.revision", value="revision")
    for test in sorted(control_ids()):
        module, _, name = test.rpartition(".test_")
        _ = ET.SubElement(suite, "testcase", classname=module, name="test_" + name)
    path = tmp_path / "suite.xml"
    ET.ElementTree(suite).write(path)
    with pytest.raises(ValueError, match="control source"):
        _ = ControlReport.from_junit(paths=[path], source="revision")


def test_same_dependency_in_two_builds_needs_both_summaries() -> None:
    phase = """DEBUG Creating build environment for: one==1
DEBUG Resolving build requirements
DEBUG Selecting: builder==1 [compatible] (builder.whl)
DEBUG Installing `builder==1` in `cache/builds-v0/one`
DEBUG Installing build requirement: builder==1
DEBUG Creating PEP 517 build environment
DEBUG Built `one==1` into `one.whl`
"""
    another = phase.replace("one", "two")
    inventory = (
        "DK build environments "
        + json.dumps({f"cache/builds-v0/{name}": ["builder==1"] for name in ("one", "two")})
        + "\n"
    )
    (build,) = ResolverLog.selections(log=phase + another + inventory, runtime={}, direct=set())
    assert build.role == "build"
    with pytest.raises(ValueError, match="Incomplete isolated build"):
        _ = ResolverLog.selections(
            log=phase + another.partition("DEBUG Installing build requirement")[0] + inventory,
            runtime={},
            direct=set(),
        )


@pytest.mark.parametrize("profile", ["postgres", "inference", "matching"])
def test_one_passing_case_cannot_qualify_an_integration(tmp_path: Path, profile: str) -> None:
    _reports(tmp_path)
    folder = tmp_path / "3.13" / profile
    result = RowResult.model_validate_json((folder / "result.json").read_bytes())
    xml = folder / "cases.xml"
    tree = ET.parse(xml)  # noqa: S314 - synthetic test suite
    suite = tree.getroot()
    only = next(
        t
        for t in suite.iter("testcase")
        if profile != "postgres" or "missing_driver" in t.attrib["name"]
    )
    suite[:] = [*suite.findall("properties"), only]
    tree.write(xml)
    save(folder / "cases.json", {only.attrib["classname"] + "." + only.attrib["name"]: "PASSED"})
    for filename in ("cases.xml", "cases.json"):
        result.evidence[filename] = hashlib.sha256((folder / filename).read_bytes()).hexdigest()
    save(folder / "result.json", result.model_dump())
    with pytest.raises(ValueError, match="mandatory cases"):
        _check_reports(tmp_path)


@pytest.mark.parametrize("damage", ["missing", "partial", "foreign", "duplicate"])
def test_incomplete_control_evidence_blocks_all_rows(tmp_path: Path, damage: str) -> None:
    _reports(tmp_path)
    path = tmp_path / "3.14/controls.json"
    report = ControlReport.model_validate_json(path.read_bytes())
    if damage == "missing":
        path.unlink()
    elif damage == "partial":
        report.passed = report.passed[:-1]
        save(path, report.model_dump())
    elif damage == "foreign":
        report.revision = "other"
        save(path, report.model_dump())
    else:
        _ = shutil.copy(path, tmp_path)
    with pytest.raises(ValueError, match=r"control report|mandatory cases"):
        _check_reports(tmp_path)


def test_skipped_or_removed_control_cannot_pass(tmp_path: Path) -> None:
    suite = ET.Element("testsuite")
    info = ET.SubElement(suite, "properties")
    _ = ET.SubElement(
        info,
        "property",
        name="dk.python",
        value=f"{sys.version_info.major}.{sys.version_info.minor}",
    )
    _ = ET.SubElement(info, "property", name="dk.revision", value="revision")
    for test in sorted(control_ids()):
        module, _, name = test.rpartition(".test_")
        _ = ET.SubElement(suite, "testcase", classname=module, name="test_" + name)
    path = tmp_path / "suite.xml"
    ET.ElementTree(suite).write(path)
    _ = ControlReport.from_junit(paths=[path], source="revision")
    _ = ET.SubElement(suite[1], "skipped")
    ET.ElementTree(suite).write(path)
    with pytest.raises(ValueError, match="Unsuccessful control"):
        _ = ControlReport.from_junit(paths=[path], source="revision")
    del suite[1]
    ET.ElementTree(suite).write(path)
    with pytest.raises(ValueError, match="mandatory cases"):
        _ = ControlReport.from_junit(paths=[path], source="revision")


def test_missing_raw_checkpoint_measurement_is_rejected(tmp_path: Path) -> None:
    row = next(row for row in ConsumerMatrix.rows() if row.name == "documents+inference")
    _fake_suite(tmp_path, row)
    path = tmp_path / "cases.xml"
    _ = path.write_text(path.read_text().replace("measured.checkpoint", "removed", 1))
    with pytest.raises(ValueError, match="measurement"):
        _ = parse_cases(row=row, path=path)


@given(data=st.data(), damage=st.sampled_from(["missing", "duplicate", "substitute"]))
def test_generated_incomplete_reports(data: st.DataObject, damage: str) -> None:
    row = data.draw(st.sampled_from([r for r in ConsumerMatrix.rows() if r.tests]))
    expected = {module + "." + case for module, case in installed_cases(row)}
    actual = list(data.draw(st.permutations(sorted(expected))))
    require_exact(expected=expected, observed=tuple(actual))
    index = data.draw(st.integers(min_value=0, max_value=len(actual) - 1))
    if damage == "missing":
        del actual[index]
    elif damage == "duplicate":
        actual.append(actual[index])
    else:
        actual[index] = "foreign." + actual[index]
    with pytest.raises(ValueError, match="mandatory cases"):
        require_exact(expected=expected, observed=tuple(actual))


@pytest.mark.parametrize(
    ("filename", "reason"),
    [
        ("isolation.txt", "Failed isolation"),
        ("media.txt", "document observations"),
        ("specialty.txt", "document observations"),
    ],
)
def test_hidden_prerequisite_failure(tmp_path: Path, filename: str, reason: str) -> None:
    _reports(tmp_path)
    folder = tmp_path / "3.14/combined"
    result = RowResult.model_validate_json((folder / "result.json").read_bytes())
    raw = folder / filename
    if filename == "isolation.txt":
        _ = raw.write_text("started\nforbidden SDK origin domain_kernel.child\nfinished\n")
    else:
        suffix = (
            " and reopened scripted transcript evidence"
            if filename == "media.txt"
            else " with odfdo"
        )
        _ = raw.write_text(raw.read_text().removesuffix(suffix))
    result.evidence[filename] = hashlib.sha256(raw.read_bytes()).hexdigest()
    save(folder / "result.json", result.model_dump())
    with pytest.raises(ValueError, match=reason):
        _check_reports(tmp_path)


_PILLOW = Selection(
    name="pillow",
    version="13.1.0",
    role="transitive",
    filename="pillow-13.1.0-cp313-cp313-manylinux_2_27_x86_64.manylinux_2_28_x86_64.whl",
)
_UPLOAD = datetime.fromisoformat("2027-01-02T09:48:01.754247Z")
_FILE = audit.RegistryFile.model_validate(
    {
        "filename": _PILLOW.filename,
        "upload_time_iso_8601": _UPLOAD,
        "digests": {"sha256": "1c15209a9b4597e39a83f3a125ffc84cb093b616e34ecd219cd42a37b250e626"},
        "yanked": False,
    }
)
_GET = "DEBUG Sending fresh GET request for: https://files.pythonhosted.org/packages/ab/cd/"
_PILLOW314 = _PILLOW.model_copy(update={"filename": _PILLOW.filename.replace("cp313", "cp314")})
_FILE314 = audit.RegistryFile(
    filename=_PILLOW314.filename,
    upload_time_iso_8601=datetime.fromisoformat("2027-01-02T09:48:23.379682Z"),
    digests={"sha256": "97465538775f73884e695ea5c8ced4bbd7326ca4b54ba693d3f1079a60664f98"},
    yanked=False,
)
_START = datetime(2027, 1, 2, 10, tzinfo=UTC)
_STOP = datetime(2027, 1, 9, 9, 50, tzinfo=UTC)


class _Artifact(BaseModel):
    url: str
    hash: str
    uploaded: datetime = Field(alias="upload-time")


class _Package(BaseModel):
    name: str
    version: str
    wheels: tuple[_Artifact, ...] = ()
    sdist: _Artifact | None = None


def test_pillow_locked_artifacts() -> None:
    lock = tomllib.loads((ROOT / "uv.lock").read_text())
    packages = TypeAdapter(list[_Package]).validate_python(lock["package"])
    (package,) = [pkg for pkg in packages if pkg.name == "pillow"]
    assert package.version == "13.1.0"
    assert lock["options"]["exclude-newer-span"] == "P7D"
    assert lock["options"]["exclude-newer-package"] == {"pillow": "2027-01-02T09:49:29.431Z"}
    files = (ROOT / "development/consumer_install/pillow-13.1.0.txt").read_bytes()
    assert (
        hashlib.sha256(files).hexdigest()
        == "e692e923408fd652e9754d8c8c76244463fee55096de254ea1d20225cdd1bafe"
    )
    approved = {
        name: (digest, datetime.fromisoformat(uploaded))
        for name, digest, uploaded in (line.split() for line in files.decode().splitlines())
    }
    assert package.sdist is not None
    selected = [package.sdist, *package.wheels]
    assert len(selected) == len(approved)
    for artifact in selected:
        digest, uploaded = approved.pop(artifact.url.rsplit("/", 1)[1])
        assert artifact.hash == "sha256:" + digest
        assert artifact.uploaded == uploaded.replace(
            microsecond=uploaded.microsecond // 1000 * 1000
        )
    assert not approved
    assert datetime.now(UTC) < datetime.fromisoformat("2027-01-09T09:49:29.430889Z"), (
        "Remove the #168 cutoff and allowlist, refresh the lock and rerun ordinary checks"
    )


def test_pillow_file_authorization() -> None:
    def decision(
        selection: Selection = _PILLOW,
        file: audit.RegistryFile = _FILE,
        clock: datetime = _START,
        profile: str = "documents",
        now: datetime = _START,
    ) -> dict[str, object]:
        return AdvisoryAudit.ages(
            selections=(selection,), files=(file,), clock=clock, profile=profile, now=now
        )[0]

    assert decision()["early"] is True
    assert decision()["eligible"] is True
    boundary = _UPLOAD + timedelta(days=7)
    assert decision(clock=boundary, now=boundary)["early"] is False
    assert decision(clock=boundary, now=boundary)["eligible"] is True
    assert decision(now=_STOP)["eligible"] is False
    assert decision(now=boundary)["eligible"] is False
    assert decision(clock=_UPLOAD - timedelta(seconds=1))["eligible"] is False
    assert decision(profile="core-wheel")["eligible"] is False
    for changes in (
        {"name": "other"},
        {"version": "13.0.0"},
        {"filename": "other.whl"},
        {"role": "build"},
        {"role": "direct"},
    ):
        assert decision(selection=_PILLOW.model_copy(update=changes))["eligible"] is False
    for changes in (
        {"filename": "other.whl"},
        {"digests": {"sha256": "a" * 64}},
        {"yanked": True},
        {"yanked": None},
        {"upload_time_iso_8601": None},
        {"upload_time_iso_8601": _UPLOAD - timedelta(days=8)},
        {"upload_time_iso_8601": _UPLOAD + timedelta(microseconds=1)},
    ):
        assert decision(file=_FILE.model_copy(update=changes))["eligible"] is False
    mixed = AdvisoryAudit.ages(
        selections=(_PILLOW, _PILLOW.model_copy(update={"name": "other"})),
        files=(_FILE, _FILE),
        clock=_START,
        profile="combined",
        now=_START,
    )
    assert [entry["eligible"] for entry in mixed] == [True, False]


def test_pillow_resolver_evidence(tmp_path: Path) -> None:
    row = next(r for r in ConsumerMatrix.rows() if r.name == "documents")
    _policy_evidence(tmp_path, python="3.13", artifact="sdk.whl", row=row)
    inventory = Inventory.model_validate_json((tmp_path / "inventory.json").read_bytes())
    log = (tmp_path / "resolver.log").read_text()
    suffix = ", pillow: 2027-01-02T09:49:29.431Z"

    def verify(text: str) -> None:
        ResolverLog.verify_install(
            log=text, inventory=inventory, row=row, artifact="sdk.whl", interval=(_START, _START)
        )

    verify(log)
    for wrong in ("", suffix + ", other: 2027-01-02T09:49:29.431Z", suffix.replace("431", "432")):
        with pytest.raises(ValueError, match="cutoff"):
            verify(log.replace(suffix, wrong))
    tools = HarnessTools.expected(row=row, inventory=inventory)
    for clock, expected in ((_START, True), (_STOP, False)):
        commands = expected_commands(
            row=row, artifact="sdk.whl", inventory=inventory, tools=tools, started=clock
        )
        assert ("--exclude-newer-package" in commands[3]) is expected
        assert all("--exclude-newer-package" not in step for step in commands[4:])


def test_strict_audit_reconciliation(tmp_path: Path) -> None:
    _reports(tmp_path)
    folder = tmp_path / "3.13/documents"
    result = RowResult.model_validate_json((folder / "result.json").read_bytes())
    path = folder / "audit.json"
    original = TypeAdapter(dict[str, object]).validate_json(path.read_bytes())
    for legacy in (
        {},
        {"exception": None},
        {
            "exception": {
                "advisory": "GHSA-rr9w-vmjp-9cg9",
                "reviewed": "2026-12-22T00:45:13.627279936Z",
                "latest": "13.0.0",
                "expires": "2027-01-30T00:00:00Z",
            }
        },
    ):
        for finding in ("GHSA-rr9w-vmjp-9cg9", "GHSA-control", ""):
            if not legacy and not finding:
                continue
            osv = TypeAdapter(dict[str, list[str]]).validate_python(original["osv"])
            if finding:
                osv["pillow==13.1.0" if finding.endswith("9cg9") else "direct==1"] = [finding]
            save(path, {**original, "osv": osv, **legacy})
            result.evidence[path.name] = hashlib.sha256(path.read_bytes()).hexdigest()
            save(folder / "result.json", result.model_dump())
            with pytest.raises(ValueError, match=r"Unresolved dependency finding|extra_forbidden"):
                _check_reports(tmp_path)


def test_strict_runner_findings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    advisory = "GHSA-rr9w-vmjp-9cg9"
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("GITHUB_SHA", "revision")
    monkeypatch.setenv("DK_PR173_PILLOW", advisory)
    row = next(r for r in ConsumerMatrix.rows() if r.name == "documents")
    candidate = runner.Candidate(
        wheel=tmp_path / "sdk.whl",
        source=tmp_path / "sdk.tar.gz",
        digests=_DIGESTS,
        revision="revision",
    )
    _policy_evidence(tmp_path, python="3.13", artifact="sdk.whl", row=row)
    inventory = Inventory.model_validate_json((tmp_path / "inventory.json").read_bytes())
    selections = (_PILLOW.model_copy(update={"version": "13.0.0"}),)
    for finding in (advisory, "GHSA-control", "clean"):
        output = tmp_path / finding
        findings = {"pillow==13.0.0": [] if finding == "clean" else [finding]}

        def install(*, output: Path, **_kwargs: object) -> None:
            _ = shutil.copyfile(tmp_path / "resolver.log", output / "resolver.log")

        with (
            patch.object(IndependentInstaller, "install_row", side_effect=install),
            patch.object(Inventory, "capture", return_value=inventory),
            patch.object(Inventory, "compare", return_value=(set(), {})),
            patch.object(ResolverLog, "selections", return_value=selections),
            patch.object(AdvisoryAudit, "registry", return_value=(_FILE,)),
            patch.object(AdvisoryAudit, "check", return_value=findings),
            patch.object(Harness, "pristine"),
            patch.object(Harness, "regressions"),
        ):
            _ = runner.run(
                row=row, python=f"3.{sys.version_info.minor}", candidate=candidate, output=output
            )
        result = RowResult.model_validate_json((output / "result.json").read_bytes())
        assert result.checks["advisories"] == ("PASSED" if finding == "clean" else "FAILED")
        raw = TypeAdapter(dict[str, object]).validate_json((output / "audit.json").read_bytes())
        assert raw["osv"] == findings
        assert "exception" not in raw


def test_pillow_report_substitution(tmp_path: Path) -> None:
    _reports(tmp_path)
    folder = tmp_path / "3.14/documents"
    result = RowResult.model_validate_json((folder / "result.json").read_bytes())
    for name, before, after, reason in (
        ("registry.json", '"yanked": false', '"yanked": true', "Unverified Pillow"),
        ("ages.json", '"early": true', '"early": false', "Dependency age"),
        ("commands.json", "pillow=2027", "other=2027", "command sequence"),
        ("resolver.log", "pillow: 2027", "other: 2027", "resolver cutoff"),
    ):
        path = folder / name
        original = path.read_text()
        changed = original.replace(before, after)
        assert changed != original
        _ = path.write_text(changed)
        result.evidence[name] = hashlib.sha256(path.read_bytes()).hexdigest()
        save(folder / "result.json", result.model_dump())
        with pytest.raises(ValueError, match=reason):
            _check_reports(tmp_path)
        _ = path.write_text(original)
        result.evidence[name] = hashlib.sha256(path.read_bytes()).hexdigest()
    save(folder / "result.json", result.model_dump())
    _check_reports(tmp_path)


@pytest.mark.parametrize("case", ["download", "interpreter", "missing", "ambiguous"])
def test_pillow_installed_file(tmp_path: Path, case: str) -> None:
    _reports(tmp_path)
    folder = tmp_path / "3.14/documents"
    result = RowResult.model_validate_json((folder / "result.json").read_bytes())
    path = folder / "resolver.log"
    log = path.read_text()
    download = f"{_GET}{_PILLOW314.filename}\n"
    assert log.count(download) == 1
    if case in {"download", "interpreter"}:
        for name in ("registry.json", "ages.json"):
            raw = (tmp_path / "3.13/documents" / name).read_bytes()
            _ = (folder / name).write_bytes(raw)
            result.evidence[name] = hashlib.sha256(raw).hexdigest()
        log = log.replace(_PILLOW314.filename, _PILLOW.filename)
        if case == "download":
            log = log.replace(f"{_GET}{_PILLOW.filename}\n", download)
    elif case == "missing":
        log = log.replace(download, "")
    else:
        log = log.replace(download, download + f"{_GET}{_PILLOW.filename}\n")
    _ = path.write_text(log)
    result.evidence[path.name] = hashlib.sha256(path.read_bytes()).hexdigest()
    save(folder / "result.json", result.model_dump())
    with pytest.raises(
        ValueError, match="Pillow interpreter" if case == "interpreter" else "Pillow download"
    ):
        _check_reports(tmp_path)
