"""Run in a fresh installed Python interpreter for each stage of the core import."""

import asyncio
import runpy
import sys
from contextlib import chdir
from importlib import import_module
from tempfile import TemporaryDirectory

_FORBIDDEN = frozenset(
    {
        "litellm",
        "langgraph",
        "openai",
        "docling",
        "docling_core",
        "linkml_runtime",
        "rdflib",
        "pyshacl",
        "jpype",
        "jnius",
        "py4j",
        "rapidfuzz",
        "sqlite3",
        "aiosqlite",
        "psycopg",
        "sqlalchemy",
        "openpyxl",
        "duckdb",
        "boto3",
        "botocore",
        "httpx",
        "httpx2",
        "httpcore2",
        "yaml",
    }
)


def _reject_process(event: str, _args: tuple[object, ...]) -> None:
    """Reject worker launches, including a private Java executable, before they run."""
    if event in {"subprocess.Popen", "os.posix_spawn", "os.spawn", "os.exec", "os.system"}:
        message = f"Unexpected process launch during cold import: {event}"
        raise RuntimeError(message)


def check_imports(*, stage: str) -> None:
    """Fail on the actual optional runtimes, allowing SDK adapter declarations."""
    sys.addaudithook(_reject_process)
    package = import_module("domain_kernel")
    for symbol in stage.split(","):
        if symbol and getattr(package, symbol) is None:
            raise ValueError("Missing public contract")
    loaded = _FORBIDDEN.intersection(sys.modules)
    if loaded:
        message = f"Unexpected runtime imports for {stage or 'root'} {sorted(loaded)}"
        raise RuntimeError(message)
    _ = sys.stdout.write(
        f"Cold import {stage or 'root'} loaded no forbidden modules or child processes.\n"
    )


async def _manual() -> None:
    """Open a normal model without loading evaluation or any private case implementation."""
    import domain_kernel as dk  # noqa: PLC0415 - inspect the initial import in this interpreter.

    def require_cold() -> None:
        if any(
            name.startswith(("domain_kernel.evaluation", "domain_kernel._evaluation"))
            for name in sys.modules
        ):
            raise RuntimeError("Manual modeling loaded evaluation")

    require_cold()
    project = await dk.Client(actor="author").create_project(name="orders")
    _ = await project.create_model(name="manual", kind=dk.ModelKind.OBSERVED, description="Orders.")
    _ = await project.get_model(name="manual")
    require_cold()


def check_evaluation(*, consumer: str) -> None:
    """Request the namespace only after modeling and check identity across repeated imports."""
    with TemporaryDirectory() as directory, chdir(directory):
        asyncio.run(_manual())
        from domain_kernel import evaluation  # noqa: PLC0415 - measure lazy access.

        initial = (evaluation.EvaluationCase, evaluation.Expectations)
        _ = runpy.run_path(consumer, run_name="__main__")
        from domain_kernel import evaluation as again  # noqa: PLC0415 - repeat after reopening.

        if again is not evaluation or initial != (
            evaluation.EvaluationCase,
            evaluation.Expectations,
        ):
            raise RuntimeError("Unstable evaluation namespace or case types")
        _ = sys.stdout.write("Manual model stayed cold. Reopened installed evaluation cases.\n")


if __name__ == "__main__":
    if sys.argv[1] == "manual":
        check_evaluation(consumer=sys.argv[2])
    else:
        check_imports(stage=sys.argv[1])
