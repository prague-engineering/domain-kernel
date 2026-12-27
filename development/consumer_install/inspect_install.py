"""Run using the pristine interpreter. Only the standard library may be imported here."""

from __future__ import annotations

import json
import platform
import sys
import sysconfig
from importlib.metadata import distribution, distributions
from pathlib import Path


def main() -> None:
    """Print distributions with their actual metadata and marker inputs."""
    sdk = distribution("domain-kernel")
    packages = [
        {
            "name": d.name,
            "version": d.version,
            "requires": d.requires or [],
            "location": str(Path(str(d.locate_file(""))).resolve()),
            "extras": d.metadata.get_all("Provides-Extra") or [],
        }
        for d in distributions()
    ]
    _ = sys.stdout.write(
        json.dumps(
            {
                "packages": packages,
                "python": platform.python_version(),
                "platform": platform.platform(),
                "machine": platform.machine(),
                "system": platform.system(),
                "implementation": platform.python_implementation(),
                "site": sysconfig.get_path("purelib"),
                "url": sdk.read_text("direct_url.json"),
            }
        )
    )


if __name__ == "__main__":
    main()
