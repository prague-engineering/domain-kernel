"""Exercise imports using only the actual installation. Executed in a fresh process."""

from __future__ import annotations

import json
import sys
from importlib import import_module
from importlib.metadata import distribution
from importlib.util import find_spec
from pathlib import Path


def main() -> None:
    """Require the real distribution, retained gateway and working optional imports."""
    import domain_kernel as dk  # noqa: PLC0415 - inspect the installed interpreter at entry

    directory = Path(str(distribution("domain-kernel").locate_file("domain_kernel"))).resolve()
    if Path(dk.__file__).resolve().parent != directory or not directory.is_relative_to(
        Path(sys.prefix).resolve()
    ):
        raise RuntimeError("Unexpected SDK origin")
    if not (directory / "py.typed").is_file() or not dk.LangGraphDiscoveryGateway:
        raise RuntimeError("Missing SDK typing marker or gateway")
    paths = {"domain_kernel": str(directory)}
    for module in sys.argv[2:]:
        if sys.argv[1] == "absent":
            if find_spec(module) is not None:
                raise RuntimeError("Unexpected optional distribution: " + module)
            continue
        loaded = import_module(module)
        if not loaded.__file__ or not Path(loaded.__file__).resolve().is_relative_to(
            Path(sys.prefix).resolve()
        ):
            raise RuntimeError("Integration outside the target environment: " + module)
        paths[module] = loaded.__file__
    _ = sys.stdout.write(json.dumps(paths))


if __name__ == "__main__":
    main()
