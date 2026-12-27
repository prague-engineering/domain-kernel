"""Run or reconcile independent package checks from the locked host environment."""

import argparse
import sys
from pathlib import Path

from development.consumer_install.matrix import PYTHONS, ConsumerMatrix
from development.consumer_install.report import reconcile, revision
from development.consumer_install.runner import Candidate, run


class _Options(argparse.Namespace):
    action: str = ""
    python: str = ""
    wheel: Path = Path()
    source: Path = Path()
    row: list[str] | None = None
    output: Path = Path()


def main() -> None:
    """Keep local selections distinct from full-matrix CI reconciliation."""
    parser = argparse.ArgumentParser(description=__doc__)
    _ = parser.add_argument("action", choices=("run", "verify"))
    _ = parser.add_argument("--python", choices=PYTHONS)
    _ = parser.add_argument("--wheel", type=Path, required=True)
    _ = parser.add_argument("--source", type=Path, required=True)
    _ = parser.add_argument("--output", "--reports", type=Path, required=True)
    rows = ConsumerMatrix.rows()
    _ = parser.add_argument("--row", action="append", choices=[row.name for row in rows])
    opts = parser.parse_args(namespace=_Options())
    source = revision()
    digests = ConsumerMatrix.artifacts(wheel=opts.wheel, source=opts.source)
    if opts.action == "verify":
        if opts.row or opts.python:
            parser.error("Verification always requires both full matrices")
        reconcile(reports=opts.output, digests=digests, source=source)
        return
    if not opts.python:
        parser.error("Select an interpreter")
    _dispatch(
        opts=opts,
        candidate=Candidate(wheel=opts.wheel, source=opts.source, digests=digests, revision=source),
    )


def _dispatch(*, opts: _Options, candidate: Candidate) -> None:
    failed: list[str] = []
    for row in ConsumerMatrix.rows():
        if opts.row and row.name not in opts.row:
            continue
        _ = sys.stdout.write(f"Checking independent {opts.python} {row.name}\n")
        _ = sys.stdout.flush()
        if not run(
            row=row,
            python=opts.python,
            candidate=candidate,
            output=opts.output / opts.python / row.name,
        ):
            failed.append(row.name)
    if failed:
        message = f"Incomplete independent installations: {failed}"
        raise SystemExit(message)


if __name__ == "__main__":
    main()
