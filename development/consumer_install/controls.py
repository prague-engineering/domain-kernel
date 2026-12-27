"""Export the mandatory control results from locked SDK jobs."""

import argparse
from pathlib import Path

from development.consumer_install.report import revision, save
from development.consumer_install.scenarios import ControlReport


class _Options(argparse.Namespace):
    junit: list[Path] | None = None
    output: Path = Path()


def main() -> None:
    """Export a compact report without the full test suite's environment or output."""
    parser = argparse.ArgumentParser(description=__doc__)
    _ = parser.add_argument("--junit", nargs="+", type=Path, required=True)
    _ = parser.add_argument("--output", type=Path, required=True)
    opts = parser.parse_args(namespace=_Options())
    if opts.junit is None:
        parser.error("Supply the raw SDK test results")
    result = ControlReport.from_junit(paths=opts.junit, source=revision())
    opts.output.mkdir(parents=True, exist_ok=True)
    save(opts.output / "controls.json", result.model_dump())


if __name__ == "__main__":
    main()
