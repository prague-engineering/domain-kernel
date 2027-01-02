"""Install one local distribution as an independent consumer using the pinned uv."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
from importlib.metadata import distributions
from pathlib import Path
from tempfile import TemporaryFile
from typing import TYPE_CHECKING, Final

from packaging.utils import canonicalize_name

from development.consumer_install import pillow
from development.consumer_install.matrix import ROOT
from development.installed_package import InstalledPackage

if TYPE_CHECKING:
    from collections.abc import Iterable
    from datetime import datetime

    from development.consumer_install.matrix import InstallationRow


def _observe_builds(workspace: Path) -> dict[str, list[str]]:
    """Read installed metadata while uv still has the isolated environments open."""
    found: dict[str, list[str]] = {}
    for site in (workspace / "cache").glob("builds-v*/.*/lib/python*/site-packages"):
        name = str(site.parents[2])
        found[name] = sorted(
            f"{canonicalize_name(dist.name)}=={dist.version}"
            for dist in distributions(path=[str(site)])
        )
    return found


def _read_build_log(stream: Iterable[str], cwd: Path) -> tuple[list[str], dict[str, list[str]]]:
    observed: dict[str, list[str]] = {}
    lines: list[str] = []
    for line in stream:
        lines.append(line)
        if line.startswith("DEBUG Calling `") and (
            ".build_wheel(" in line or ".prepare_metadata_for_build_wheel(" in line
        ):
            observed.update(_observe_builds(cwd))
    return lines, observed


def _install_with_inventory(
    args: tuple[str, ...], *, cwd: Path, env: dict[str, str], log: Path
) -> subprocess.CompletedProcess[str]:
    """Collect uv diagnostics and a separate on-disk account of backend dependencies."""
    with (
        TemporaryFile(mode="w+t") as output,
        subprocess.Popen(  # noqa: S603 - fixed uv install command, no shell
            args, cwd=cwd, env=env, stdout=output, stderr=subprocess.PIPE, text=True
        ) as child,
    ):
        if child.stderr is None:
            raise RuntimeError("Missing resolver stream")
        lines, observed = _read_build_log(child.stderr, cwd)
        _ = output.seek(0)
        stdout = output.read()
    # Append after the resolver output so no uv phase can subsume these observations.
    stderr = "".join(lines).replace(str(cwd), "<workspace>").replace(str(ROOT), "<checkout>")
    observations = json.dumps(observed, sort_keys=True).replace(str(cwd), "<workspace>")
    _ = log.write_text(f"{stderr}\nDK build environments {observations}\n")
    return subprocess.CompletedProcess(args, child.returncode, stdout, stderr)


class IndependentInstaller:
    """Own only a single disposable workspace. Never synchronize a project here."""

    def __init__(self, *, workspace: Path, python: str) -> None:
        """Select an installed interpreter before removing inherited environment settings."""
        self.workspace: Final = workspace.resolve()
        if self.workspace.is_relative_to(ROOT) or any(self.workspace.iterdir()):
            raise ValueError("Use an empty directory outside this checkout")
        uv = shutil.which("uv")
        if not uv:
            raise OSError("Install the pinned uv")
        self.uv: Final = uv
        self.python: Final = python
        self.interpreter: Final = subprocess.check_output(  # noqa: S603 - fixed uv arguments
            [uv, "python", "find", "--no-config", "--no-project", "--no-python-downloads", python],
            cwd=self.workspace,
            text=True,
        ).strip()
        paths = [str(Path(uv).parent), str(Path(self.interpreter).parent), "/usr/bin", "/bin"]
        if ffmpeg := shutil.which("ffmpeg"):
            paths.insert(0, str(Path(ffmpeg).parent))
        self.env: Final = {
            "HOME": str(self.workspace),
            "PATH": os.pathsep.join(paths),
            "TMPDIR": str(self.workspace),
            "UV_CACHE_DIR": str(self.workspace / "cache"),
            # Four fresh jobs can fetch multi-GB profiles at the same time.
            # Limit downloads per resolver without sharing any cache entries.
            "UV_CONCURRENT_DOWNLOADS": "4",
            "LANG": "C.UTF-8",
            "LC_ALL": "C.UTF-8",
            "UV_NO_PROGRESS": "1",
        }
        self.commands: Final[list[tuple[str, ...]]] = []
        self.package: Final = InstalledPackage(
            workspace=self.workspace,
            python=python,
            executable=self.workspace / ".venv/bin/python",
            record=self.commands.append,
        )

    def run(self, *args: str, cwd: Path | None = None, log: Path | None = None) -> str:
        """Capture a command and keep resolver diagnostics even when resolution fails."""
        self.commands.append(args)
        if log is not None:
            result = _install_with_inventory(args, cwd=self.workspace, env=self.env, log=log)
        else:
            result = subprocess.run(  # noqa: S603 - fixed arguments, no shell
                args,
                cwd=cwd or self.workspace,
                env=self.env,
                text=True,
                capture_output=True,
                check=False,
            )
        if result.returncode:
            detail = result.stderr[-1100:] + result.stdout[-700:]
            msg = f"{Path(args[0]).name} failed ({result.returncode}): {detail}"
            raise RuntimeError(msg)
        return result.stdout + (result.stderr if "check" in args else "")

    def recorded_commands(self) -> list[list[str]]:
        """Keep executable names and all arguments without user-specific paths."""

        def clean(arg: str) -> str:
            if arg == self.interpreter:
                return f"python{self.python}"
            if arg == self.uv:
                return "uv"
            return arg.replace(str(self.workspace), "<workspace>").replace(str(ROOT), "<checkout>")

        return [[clean(arg) for arg in command] for command in self.commands]

    def install(
        self, *, spec: str, log: Path, index: str | None = None, early: bool = False
    ) -> InstalledPackage:
        """Install from metadata alone. A loopback index is reserved for controlled tests."""
        exe = str(self.package.executable)
        _ = self.run(self.uv, "venv", "--no-config", "--python", self.interpreter, ".venv")
        found = self.run(
            exe,
            "-I",
            "-c",
            """import sys,importlib.metadata as m
print(sys.version_info[1],len([*m.distributions()]))""",
        )
        if found.strip() != f"{self.python.split('.')[1]} 0":
            raise ValueError("Wrong Python or seeded virtual environment")
        if index is not None and not index.startswith("http://127.0.0.1:"):
            raise ValueError("Only a local controlled test index is permitted")
        _ = self.run(
            self.uv,
            "-v",
            "pip",
            "install",
            "--no-config",
            "--exclude-newer",
            "7 days",
            *(("--exclude-newer-package", f"pillow={pillow.CUTOFF}") if early else ()),
            "--python",
            exe,
            *(("--index-url", index) if index else ()),
            spec,
            log=log,
        )
        return self.package

    def install_row(
        self, *, row: InstallationRow, artifact: Path, digest: str, output: Path, started: datetime
    ) -> InstalledPackage:
        """Bind the install to an immutable copy and retain its resolver and freeze records."""
        target = self.workspace / artifact.name
        _ = shutil.copyfile(artifact, target)
        if hashlib.sha256(target.read_bytes()).hexdigest() != digest:
            raise ValueError("Artifact digest mismatch")
        installed = self.install(
            spec=row.spec(artifact=target),
            log=output / "resolver.log",
            early=pillow.cutoff(profile=row.name, started=started),
        )
        if hashlib.sha256(target.read_bytes()).hexdigest() != digest:
            raise ValueError("Artifact changed during installation")
        for operation in ("freeze", "check"):
            result = self.run(
                self.uv, "pip", operation, "--no-config", "--python", str(installed.executable)
            )
            _ = (output / f"{operation}.txt").write_text(
                result.replace(str(self.workspace), "<workspace>")
            )
        return installed
