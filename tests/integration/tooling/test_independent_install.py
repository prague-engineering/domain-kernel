"""Control the installer input with a loopback-only Simple API, including isolated builds."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import sys
import tarfile
from contextlib import contextmanager
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from io import BytesIO
from pathlib import Path
from threading import Thread
from typing import TYPE_CHECKING
from zipfile import ZipFile, ZipInfo

import pytest

from development.consumer_install import installer as installer_module
from development.consumer_install.harness import install_observer
from development.consumer_install.installer import IndependentInstaller
from development.consumer_install.inventory import ResolverLog
from development.consumer_install.matrix import ROOT, ConsumerMatrix

if TYPE_CHECKING:
    from collections.abc import Generator


pytestmark = pytest.mark.integration
_PYTHON = f"{sys.version_info.major}.{sys.version_info.minor}"


def _wheel(name: str, version: str = "1", requirement: str = "") -> tuple[str, bytes]:
    stem = f"{name}-{version}"
    metadata = f"Metadata-Version: 2.3\nName: {name}\nVersion: {version}\n"
    if requirement:
        metadata += f"Requires-Dist: {requirement}\n"
    data = BytesIO()
    with ZipFile(data, mode="w") as wheel:
        wheel.writestr(ZipInfo(filename=stem + ".dist-info/METADATA"), metadata + "\n")
        wheel.writestr(
            ZipInfo(filename=stem + ".dist-info/WHEEL"),
            "Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n",
        )
        wheel.writestr(ZipInfo(filename=stem + ".dist-info/RECORD"), "")
    return stem + "-py3-none-any.whl", data.getvalue()


@contextmanager
def _index(packages: dict[str, tuple[str, bytes]]) -> Generator[str]:
    class Handler(BaseHTTPRequestHandler):
        def do_HEAD(self) -> None:
            self.do_GET()

        def do_GET(self) -> None:
            name = self.path.strip("/")
            if name in packages:
                records = [
                    {
                        "filename": file,
                        "url": "/" + file,
                        "hashes": {"sha256": hashlib.sha256(content).hexdigest()},
                        "upload-time": "2025-01-01T00:00:00Z",
                    }
                    for key, (file, content) in packages.items()
                    if key.partition("#")[0] == name
                ]
                payload = json.dumps(
                    {"meta": {"api-version": "1.4"}, "name": name, "files": records}
                ).encode()
                kind = "application/vnd.pypi.simple.v1+json"
            elif name in dict(packages.values()):
                payload = dict(packages.values())[name]
                kind = "application/octet-stream"
            else:
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            if self.command != "HEAD":
                _ = self.wfile.write(payload)

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/"
        finally:
            server.shutdown()
            thread.join()


def _source(path: Path) -> None:
    name, wheel = _wheel("example", requirement="sample>=1,<3")
    backend = b"""from pathlib import Path
def get_requires_for_build_wheel(config_settings=None):
    return ["dynamic==1"]
def build_wheel(wheel_directory, config_settings=None, metadata_directory=None):
    wheel, = Path.cwd().glob("*.whl")
    (Path(wheel_directory) / wheel.name).write_bytes(wheel.read_bytes())
    return wheel.name
"""
    config = b"""[build-system]
requires = ["builder==1"]
build-backend = "backend"
backend-path = ["."]
"""
    with tarfile.open(path, "w:gz") as archive:
        for filename, content in {
            "pyproject.toml": config,
            "backend.py": backend,
            name: wheel,
        }.items():
            info = tarfile.TarInfo("example-1/" + filename)
            info.size = len(content)
            archive.addfile(info, BytesIO(content))


def test_independent_resolution_and_build_inventory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    locked = tmp_path / "development"
    locked.mkdir()
    host = IndependentInstaller(workspace=locked, python=_PYTHON)
    _ = (locked / "pyproject.toml").write_text("""[project]
name = "locked"
version = "1"
requires-python = ">=3.13"
dependencies = ["sample>=1,<3"]
""")
    with _index({"sample": _wheel("sample")}) as index:
        _ = host.run(
            host.uv,
            "lock",
            "--no-config",
            "--exclude-newer",
            "7 days",
            "--index-url",
            index,
            "--python",
            host.interpreter,
        )
    assert 'name = "sample"\nversion = "1"' in (locked / "uv.lock").read_text()
    monkeypatch.setenv("UV_PROJECT", str(locked))
    monkeypatch.setenv("UV_CONSTRAINT", str(locked / "uv.lock"))
    monkeypatch.setenv("UV_CACHE_DIR", str(locked / "cache"))
    monkeypatch.setenv("UV_CONCURRENT_DOWNLOADS", "50")
    monkeypatch.setenv("PYTHONPATH", str(ROOT / "src"))
    workspace = tmp_path / "independent"
    workspace.mkdir()
    consumer = IndependentInstaller(workspace=workspace, python=_PYTHON)
    assert consumer.env["UV_CONCURRENT_DOWNLOADS"] == "4"
    assert consumer.env["UV_CACHE_DIR"] == str(workspace.resolve() / "cache")
    source = workspace / "example-1.tar.gz"
    _source(source)
    log = tmp_path / "resolver.log"
    packages = {
        "sample": _wheel("sample", "2"),
        "builder": _wheel("builder", requirement="helper==1"),
        "helper": _wheel("helper"),
        "dynamic": _wheel("dynamic"),
    }
    with _index(packages) as index:
        installed = consumer.install(spec=source.as_uri(), log=log, index=index)
    actual = consumer.run(
        str(installed.executable),
        "-I",
        "-c",
        "from importlib.metadata import version;print(version('sample'))",
    )
    assert actual.strip() == "2"
    selected = ResolverLog.selections(
        log=log.read_text(), runtime={"sample": "2"}, direct={"sample"}
    )
    assert {s.name for s in selected if s.role == "build"} == {"helper", "builder", "dynamic"}

    for removed in ("dynamic", "helper|builder"):
        partial = re.sub(
            rf"^DEBUG Installing build requirements?: .*({removed})==1.*$",
            "",
            log.read_text(),
            flags=re.MULTILINE,
        )
        with pytest.raises(ValueError, match="Incomplete isolated build"):
            _ = ResolverLog.selections(log=partial, runtime={"sample": "2"}, direct={"sample"})

    for removed_phase in (
        r"^DEBUG Installing extra requirements[^\n]*[\s\S]*?^DEBUG Installing .*: dynamic==1$",
        r"^DEBUG Installing (?:extra req.*|`.*dynamic==1.*|build requirement: dynamic==1)$",
    ):
        partial = re.sub(removed_phase, "", log.read_text(), flags=re.MULTILINE)
        assert "Installing extra requirements for build backend" not in partial
        with pytest.raises(ValueError, match="Incomplete isolated build"):
            _ = ResolverLog.selections(log=partial, runtime={"sample": "2"}, direct={"sample"})


def test_build_excludes_tool_caches(tmp_path: Path) -> None:
    project = tmp_path / "source"
    _ = shutil.copytree(ROOT / "src", project / "src", ignore=shutil.ignore_patterns("__pycache__"))
    (project / "docs").mkdir()
    for name in ("pyproject.toml", "LICENSE", "docs/pypi.md"):
        _ = shutil.copyfile(ROOT / name, project / name)
    cache = project / "src/domain_kernel/discovery/.ruff_cache"
    cache.mkdir(exist_ok=True)
    _ = (cache / "CACHEDIR.TAG").write_text("Local cache")
    (tmp_path / "empty").mkdir()
    installer = IndependentInstaller(workspace=tmp_path / "empty", python=_PYTHON)
    _ = installer.run(installer.uv, "build", "--no-sources", cwd=project)
    (wheel,) = (project / "dist").glob("*.whl")
    (sdist,) = (project / "dist").glob("*.tar.gz")
    with ZipFile(wheel) as archive, tarfile.open(sdist) as source:
        assert not any(".ruff_cache" in path for path in archive.namelist())
        assert not any(".ruff_cache" in path for path in source.getnames())
    _ = ConsumerMatrix.artifacts(wheel=wheel, source=sdist)
    with ZipFile(wheel, "a") as archive:
        entry = ZipInfo(filename="domain_kernel/discovery/.ruff_cache/CACHEDIR.TAG")
        archive.writestr(entry, "unexpected")
    with pytest.raises(ValueError, match="SDK files"):
        _ = ConsumerMatrix.artifacts(wheel=wheel, source=sdist)


def test_project_interpreter_command(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    checkout = tmp_path / "checkout"
    workspace = tmp_path / "consumer"
    checkout.mkdir()
    workspace.mkdir()
    host = IndependentInstaller(workspace=checkout, python=_PYTHON)
    _ = host.run(host.uv, "venv", "--no-config", "--python", host.interpreter, ".venv")
    monkeypatch.setenv("VIRTUAL_ENV", str(checkout / ".venv"))
    monkeypatch.setattr(installer_module, "ROOT", checkout)
    installer = IndependentInstaller(workspace=workspace, python=_PYTHON)
    _ = installer.run(
        installer.uv, "venv", "--no-config", "--python", installer.interpreter, ".venv"
    )
    assert installer.recorded_commands() == [
        ["uv", "venv", "--no-config", "--python", f"python{_PYTHON}", ".venv"]
    ]


def test_backtracking_only_credits_the_installed_version(tmp_path: Path) -> None:
    installer = IndependentInstaller(workspace=tmp_path, python=_PYTHON)
    log = tmp_path / "resolver.log"
    packages = {"sample": _wheel("sample", "2", "missing==1"), "sample#old": _wheel("sample")}
    with _index(packages) as index:
        package = installer.install(spec="sample", log=log, index=index)
    actual = installer.run(
        str(package.executable),
        "-I",
        "-c",
        "from importlib.metadata import version;print(version('sample'))",
    ).strip()
    assert "Selecting: sample==2" in log.read_text()
    assert actual == "1"
    (chosen,) = ResolverLog.selections(
        log=log.read_text(), runtime={"sample": actual}, direct={"sample"}
    )
    assert chosen.filename == "sample-1-py3-none-any.whl"


def _isolated_site(installer: IndependentInstaller) -> Path:
    _ = installer.run(
        installer.uv, "venv", "--no-config", "--python", installer.interpreter, ".venv"
    )
    site = Path(
        installer.run(
            str(installer.package.executable),
            "-I",
            "-c",
            "import sysconfig;print(sysconfig.get_path('purelib'))",
        ).strip()
    )
    assert site.resolve().is_relative_to(installer.workspace)
    install_observer(site)
    # A vendor customization must not displace our observer.
    _ = (site / "sitecustomize.py").write_text("# vendor initialization")
    return site


def test_source_import_and_caught_graph_attempt_fail(tmp_path: Path) -> None:
    installer = IndependentInstaller(workspace=tmp_path, python=_PYTHON)
    tool = ROOT / "development/consumer_install"
    installer.env["PYTHONPATH"] = str(ROOT / "src")
    with pytest.raises(RuntimeError, match="Unexpected SDK origin"):
        _ = installer.run(sys.executable, "-s", str(tool / "probe.py"), "absent")
    site = _isolated_site(installer)
    _ = installer.run(
        str(installer.package.executable),
        "-I",
        "-c",
        "try: import langgraph\nexcept RuntimeError: pass",
    )
    assert "forbidden external langgraph import" in (site / "consumer-events.txt").read_text()


@pytest.mark.parametrize("namespace", [False, True])
def test_transient_checkout_import_is_remembered(tmp_path: Path, *, namespace: bool) -> None:
    installer = IndependentInstaller(workspace=tmp_path, python=_PYTHON)
    site = _isolated_site(installer)
    package = site / "domain_kernel"
    package.mkdir()
    _ = (package / "__init__.py").write_text("")
    external = tmp_path / "checkout/src/domain_kernel"
    external.mkdir(parents=True)
    if namespace:
        (external / "child").mkdir()
    else:
        _ = (external / "child.py").write_text("value = 1")
    _ = installer.run(
        str(installer.package.executable),
        "-I",
        "-c",
        """import domain_kernel,sys
from unittest.mock import patch
with patch.dict(sys.modules), patch.object(domain_kernel, '__path__', [sys.argv[1]]):
    try:
        import domain_kernel.child
    except RuntimeError:
        pass
assert "domain_kernel.child" not in sys.modules
""",
        str(external),
    )
    events = (site / "consumer-events.txt").read_text().splitlines()
    assert "forbidden SDK origin domain_kernel.child" in events
    assert any(event.startswith("finished ") for event in events)


def test_checkout_execution_by_direct_loader(tmp_path: Path) -> None:
    installer = IndependentInstaller(workspace=tmp_path, python=_PYTHON)
    site = _isolated_site(installer)
    outside = tmp_path / "source/domain_kernel/child.py"
    outside.parent.mkdir(parents=True)
    _ = outside.write_text("raise AssertionError('checkout code executed')")
    _ = installer.run(
        str(installer.package.executable),
        "-I",
        "-c",
        """import importlib.util,sys
from unittest.mock import patch
spec=importlib.util.spec_from_file_location('domain_kernel.child', sys.argv[1])
child=importlib.util.module_from_spec(spec)
with patch.dict(sys.modules, {spec.name: child}):
    try:
        spec.loader.exec_module(child)
    except RuntimeError:
        pass
assert spec.name not in sys.modules
""",
        str(outside),
    )
    assert "forbidden SDK origin" in (site / "consumer-events.txt").read_text()


def test_nested_origin_and_harness_dependency_are_detected(tmp_path: Path) -> None:
    installer = IndependentInstaller(workspace=tmp_path, python=_PYTHON)
    site = _isolated_site(installer)
    installer.env["DK_HARNESS_IMPORTS"] = "test_helper"
    _ = (site / "test_helper.py").write_text("value=42")
    package = site / "domain_kernel"
    package.mkdir()
    _ = (package / "__init__.py").write_text("""import importlib
try:
    import test_helper
except RuntimeError:
    pass
try:
    importlib.import_module("test_helper")
except RuntimeError:
    pass
""")
    _ = installer.run(
        str(installer.package.executable),
        "-I",
        "-c",
        """import test_helper,domain_kernel,sys,types
child=types.ModuleType('domain_kernel.child')
child.__file__=sys.argv[1]
sys.modules[child.__name__]=child
""",
        str(ROOT / "src/domain_kernel/configuration.py"),
    )
    events = (site / "consumer-events.txt").read_text().splitlines()
    assert "forbidden SDK origin domain_kernel.child" in events
    assert "forbidden SDK origin domain_kernel" not in events
    denied = "forbidden harness import test_helper by domain_kernel"
    assert [event for event in events if event == denied] == [denied, denied]
