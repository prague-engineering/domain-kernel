"""Drive detached consumers first and add the minimal locked pytest closure afterwards."""

from __future__ import annotations

import hashlib
import os
import shutil
from http import HTTPStatus
from http.client import HTTPSConnection
from pathlib import Path
from typing import TYPE_CHECKING, Final
from urllib.parse import urlsplit

from pydantic import TypeAdapter

from development.consumer_install.installation_evidence import check_isolation
from development.consumer_install.inventory import Inventory
from development.consumer_install.matrix import ROOT
from development.consumer_install.report import parse_cases, save
from development.consumer_install.tools import HarnessTools
from development.package_profiles import CHECKS
from development.wire2.check import check_consumer

if TYPE_CHECKING:
    from development.consumer_install.installer import IndependentInstaller
    from development.consumer_install.matrix import InstallationRow
    from development.consumer_install.report import Verdict

_HERE = Path(__file__).parent


def provision_vocabulary(*, root: Path) -> Path:
    """Stage tiktoken's pinned data file before prohibiting consumer network access."""
    host = "openaipublic.blob.core.windows.net"
    path = "/encodings/o200k_base.tiktoken"
    expected = "446a9538cb6c348e3516120d7c08b09f57c36495e2acfffe59a5bf8b0cfb1a2d"
    connection = HTTPSConnection(host, timeout=45)
    try:
        connection.request("GET", path)
        response = connection.getresponse()
        if response.status != HTTPStatus.OK:
            raise OSError("Unable to provision the offline o200k_base vocabulary")
        data = response.read()
    finally:
        connection.close()
    if hashlib.sha256(data).hexdigest() != expected:
        raise ValueError("Unexpected o200k_base vocabulary digest")
    cache = root / "vocabulary"
    cache.mkdir()
    # Match the cache name used by tiktoken. SHA-256 above verifies the data.
    key = hashlib.sha1(f"https://{host}{path}".encode(), usedforsecurity=False).hexdigest()
    _ = (cache / key).write_bytes(data)
    return cache


def _import_roots(site: Path) -> set[str]:
    return {
        entry.name.split(".")[0]
        for entry in site.iterdir()
        if (entry.is_dir() and "." not in entry.name) or entry.suffix in {".py", ".so"}
    }


def check_java(site: Path) -> None:
    """Reject system-independent evidence of a bundled Java runtime."""
    if any(
        p.name.lower() in {"java", "java.exe", "libjvm.so", "libjvm.dylib", "jvm.dll"}
        and p.is_file()
        for p in site.rglob("*")
    ):
        raise ValueError("Bundled Java runtime")


def install_observer(site: Path) -> None:
    """Start from the isolated site directory, even with a vendor sitecustomize module."""
    module = site / "_dk_consumer_observer.py"
    hook = module.with_suffix(".pth")
    if any(p.exists() for p in (module, hook, site / "sitecustomize.py")):
        raise ValueError("Pre-existing interpreter customization")
    _ = shutil.copyfile(_HERE / "observer.py", module)
    _ = hook.write_text("import _dk_consumer_observer\n", encoding="ascii")


class Harness:
    """Keep probes and their setup separate from the SDK and the host test environment."""

    def __init__(self, *, installer: IndependentInstaller, inventory: Inventory) -> None:
        """Prepare per-installation observation paths."""
        self.installer: Final = installer
        self.inventory: Final = inventory
        self.exe: Final = str(installer.package.executable)
        self.root: Final = installer.workspace
        self.events: Final = inventory.site / "consumer-events.txt"

    def observe(self) -> None:
        """Observe cold starts, including the quickstart's isolated child interpreter."""
        check_java(self.inventory.site)
        if self.inventory.system == "Linux" and (
            shutil.which("java") or any(Path("/usr/lib/jvm").glob("*/bin/java"))
        ):
            raise ValueError("Require a Java-free Linux runner")
        install_observer(self.inventory.site)
        self.installer.env.update(
            {
                "LITELLM_LOCAL_MODEL_COST_MAP": "True",
                "HF_HUB_OFFLINE": "1",
                "TRANSFORMERS_OFFLINE": "1",
            }
        )

    def check_events(self) -> None:
        """Even a swallowed import or connection failure must invalidate this row."""
        check_isolation(self.events)

    def _script(self, path: Path, *args: str) -> str:
        directory = self.root / path.stem
        directory.mkdir()
        if path.name == "recruitment_quickstart.py":
            manifest = Path("notebooks/fixtures/sources.json")
            (directory / manifest).parent.mkdir(parents=True)
            _ = shutil.copyfile(path.parent / manifest, directory / manifest)
        target = shutil.copy(path, directory)
        return self.installer.run(self.exe, "-I", str(target), *args)

    def pristine(self, *, row: InstallationRow, output: Path, checks: dict[str, Verdict]) -> None:
        """Run public journeys with no pytest or project packages available."""
        if "documents" in row.extras:
            self.installer.env["TIKTOKEN_CACHE_DIR"] = str(provision_vocabulary(root=self.root))
        self.observe()
        modules = [
            case.module
            for name, case in CHECKS.items()
            if case.module and (not row.extras or name in row.extras)
        ]
        if "ontology" in row.extras:
            modules.append("pyshacl")
        origins = self._script(_HERE / "probe.py", "present" if row.extras else "absent", *modules)
        _ = (output / "origins.json").write_text(origins)
        checks["origins"] = "PASSED"
        if row.tests:
            self._journeys(row=row, output=output)
            checks["pristine"] = "PASSED"
        if not row.extras:
            _ = (output / "quickstart.txt").write_text(
                self._script(ROOT / "examples/recruitment_quickstart.py")
            )
            checks["quickstart"] = "PASSED"
            check_consumer(package=self.installer.package)
            checks["portable"] = "PASSED"
        if "documents" in row.extras:
            for ext in ("specialty", "media"):
                if "documents-" + ext in row.extras:
                    directory = self.root / ext
                    directory.mkdir()
                    script = shutil.copy(_HERE / "documents.py", directory)
                    observed = self.installer.run(self.exe, "-I", str(script), ext, cwd=directory)
                    _ = (output / f"{ext}.txt").write_text(observed)
                    checks["documents-" + ext] = "PASSED"
            if "inference" in row.extras:
                checks["inference"] = "PASSED"
        self.check_events()

    def _journeys(self, *, row: InstallationRow, output: Path) -> None:
        if "postgres" in row.extras:
            if not (dsn := os.environ.get("DK_TEST_POSTGRES_DSN")):
                raise OSError("Supply a disposable PostgreSQL DSN")
            parsed = urlsplit(dsn)
            self.installer.env.update(
                {
                    "DK_TEST_POSTGRES_DSN": dsn,
                    "DK_PROBE_DB_HOST": parsed.hostname or "",
                    "DK_PROBE_DB_PORT": str(parsed.port or 5432),
                }
            )
        directory = self.root / "journeys"
        for name in (
            "tests/support/inference.py",
            "tests/support/discovery/delivery.py",
            "tests/support/discovery/make_request.py",
            "development/consumer_install/journeys.py",
        ):
            (directory / name).parent.mkdir(parents=True, exist_ok=True)
            _ = shutil.copyfile(ROOT / name, directory / name)
        if "linkml" in row.extras:
            _ = shutil.copyfile(
                ROOT / "tests/integration/modeling/fixtures/wire2/authored.json",
                directory / "authored.json",
            )
        extras = [e for e in row.extras if not e.startswith("documents-")]
        raw = self.installer.run(
            self.exe,
            "-E",
            "-s",
            "-m",
            "development.consumer_install.journeys",
            *extras,
            cwd=directory,
        )
        if TypeAdapter(list[str]).validate_json(raw) != extras:
            raise ValueError("Incomplete pristine journeys")
        save(output / "pristine.json", extras)

    def regressions(
        self, *, row: InstallationRow, artifact: Path, output: Path, revision: str
    ) -> None:
        """Run only detached tests against the previously captured runtime inventory."""
        runtime_imports = _import_roots(self.inventory.site)
        expected = HarnessTools.expected(row=row, inventory=self.inventory)
        pins = expected.pins
        if pins:
            _ = self.installer.run(
                self.installer.uv,
                "pip",
                "install",
                "--no-config",
                "--exclude-newer",
                "7 days",
                "--no-deps",
                "--python",
                self.exe,
                *pins,
            )
        _ = self.installer.run(
            self.installer.uv, "pip", "check", "--no-config", "--python", self.exe
        )
        after = Inventory.capture(installer=self.installer, artifact=artifact)
        if not self.inventory.indexed.items() <= after.indexed.items():
            raise ValueError("The test harness changed the observed runtime graph")
        added = _import_roots(self.inventory.site) - runtime_imports
        self.installer.env["DK_HARNESS_IMPORTS"] = ",".join(sorted(added))
        self.installer.env["DK_RUNTIME_IMPORTS"] = ",".join(sorted(runtime_imports))
        tools = HarnessTools(
            added={
                name: dist.version
                for name, dist in after.indexed.items()
                if name not in self.inventory.indexed
            },
            protected=tuple(sorted(added)),
        )
        save(output / "harness.json", tools.model_dump())
        if tools != expected:
            raise ValueError("Unexpected test harness distribution or import root")
        self.installer.env.update(DK_TEST_REVISION=revision, DK_TEST_PROFILE=row.name)
        _ = shutil.copyfile(_HERE / "installed_session.py", self.root / "conftest.py")
        self._copy_cases(row=row)
        try:
            _ = self.installer.run(
                self.exe,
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
            )
        finally:
            if (self.root / "cases.xml").exists():
                _ = shutil.copyfile(self.root / "cases.xml", output / "cases.xml")
                save(output / "cases.json", parse_cases(path=output / "cases.xml", row=row))
        self.check_events()

    def _copy_cases(self, *, row: InstallationRow) -> None:
        for folder in (
            "tests/support",
            "tests/integration/discovery/infrastructure/fixtures",
            "tests/integration/modeling/fixtures",
        ):
            _ = shutil.copytree(
                ROOT / folder, self.root / folder, ignore=shutil.ignore_patterns("__pycache__")
            )
        for path in (
            "examples/recover_discovery.py",
            "tests/integration/conftest.py",
            *(c.split("::")[0] for c in row.tests),
        ):
            (self.root / path).parent.mkdir(exist_ok=True, parents=True)
            _ = shutil.copyfile(ROOT / path, self.root / path)
        _ = (self.root / "pytest.ini").write_text(
            """[pytest]
pythonpath = .
markers = integration
asyncio_default_fixture_loop_scope = function
addopts = --import-mode=importlib
"""
        )
