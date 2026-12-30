"""Versioned limits and stage names for schema discovery."""

from typing import final


@final
class SchemaDiscoveryPolicy:
    """Define the persisted schema discovery version and its execution limits."""

    SCHEMA_V23 = "schema-discovery-v23"
    DISCOVERY_MAX_PROPOSALS = 128
    DISCOVERY_MAX_OUTPUT_BYTES = 512 * 1024
    DISCOVERY_TIMEOUT_SECONDS = 2400.0
    DISCOVERY_STAGE_TIMEOUT_SECONDS = 600.0
    DISCOVERY_STAGE_ATTEMPTS = 4

    @classmethod
    def consolidation_limits(
        cls, *, explicit: frozenset[str], timeout: float, output: int, proposals: int
    ) -> tuple[float, int, int]:
        """Resolve only defaults that differ from standalone extraction."""
        return (
            timeout if "timeout_seconds" in explicit else cls.DISCOVERY_TIMEOUT_SECONDS,
            output if "max_output_bytes" in explicit else cls.DISCOVERY_MAX_OUTPUT_BYTES,
            proposals if "max_proposals" in explicit else cls.DISCOVERY_MAX_PROPOSALS,
        )

    COMPACT_ORIENTATION_STAGE = "schema-compact-orientation"
    COMPACT_DRAFT_STAGE = "schema-compact-draft"
    COMPACT_REPAIR_STAGE = "schema-compact-repair"
    MAPPING_STAGE = "schema-mapping"
    COMPACT_STAGES = (
        COMPACT_ORIENTATION_STAGE,
        COMPACT_DRAFT_STAGE,
        COMPACT_REPAIR_STAGE,
    )
