"""Consumer case catalogue shared by the independent and locked installations."""

from dataclasses import dataclass
from types import MappingProxyType
from typing import Final


@dataclass(frozen=True, slots=True, kw_only=True)
class ExtraCheck:
    """Describe the import and behavioral checks for one optional dependency group."""

    module: str | None
    tests: tuple[str, ...]
    requires: tuple[str, ...] = ()


CHECKS: Final = MappingProxyType(
    {
        # The compatibility extra for staged discovery has no external runtime.
        "discovery-workflow": ExtraCheck(
            module=None,
            tests=(
                "tests/integration/discovery/test_discovery_workflow.py::test_staged_discovery_requires_quoted_evidence_and_replays",
            ),
        ),
        "documents": ExtraCheck(
            module="docling",
            tests=(
                "tests/integration/sources/test_docling_sources.py",
                "tests/integration/sources/test_tabular_sources.py",
            ),
        ),
        "documents-specialty": ExtraCheck(
            module="odfdo",
            requires=("documents",),
            tests=("tests/integration/sources/test_docling_sources.py",),
        ),
        "documents-media": ExtraCheck(
            module="whisper",
            requires=("documents",),
            tests=("tests/integration/sources/test_docling_sources.py",),
        ),
        "inference": ExtraCheck(
            module="litellm",
            tests=("tests/unit/discovery/infrastructure/test_litellm_gateway.py",),
        ),
        "linkml": ExtraCheck(
            module="linkml_runtime",
            tests=("tests/integration/modeling/interchange/test_linkml_projection.py",),
        ),
        "matching": ExtraCheck(
            module="rapidfuzz",
            tests=("tests/integration/reconciliation/test_reconciliation.py",),
        ),
        "ontology": ExtraCheck(
            module="rdflib",
            tests=(
                "tests/integration/modeling/interchange/test_ontology_loading.py",
                "tests/integration/modeling/interchange/test_rdf_projection.py",
            ),
        ),
        "postgres": ExtraCheck(
            module="psycopg",
            tests=("tests/integration/shared/infrastructure/test_postgresql.py",),
        ),
        "s3": ExtraCheck(
            module="boto3",
            tests=(
                "tests/integration/sources/infrastructure/test_remote_adapters.py::test_s3_pages_and_reads_the_inspected_version",
                "tests/integration/sources/infrastructure/test_remote_adapters.py::test_s3_artifact_recovers_only_the_exact_conditional_write",
                "tests/integration/sources/infrastructure/test_remote_adapters.py::test_s3_graph_read_requires_exact_manifest",
            ),
        ),
        "sharepoint": ExtraCheck(
            module="httpx",
            tests=(
                "tests/integration/sources/infrastructure/test_remote_adapters.py::test_graph_download_keeps_credentials_at_graph",
                "tests/integration/sources/infrastructure/test_remote_adapters.py::test_graph_cancellation_releases_the_request_without_closing_borrowed_client",
                "tests/integration/sources/infrastructure/test_remote_adapters.py::test_entra_authentication_uses_the_tenant_and_sanitizes_provider_failures",
            ),
        ),
    }
)
