"""Check database administration through the installed, provider-free package."""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from typing import assert_type

import domain_kernel as dk


def actor() -> None:
    """Bind the host identity once, including private and named policy checks."""
    if dk.Client().actor != "local:default":
        raise RuntimeError("Unexpected private actor")
    policy = dk.AuthorizationPolicy(require_explicit_actor=True)
    config = dk.ClientConfiguration(authorization=policy)
    try:
        _ = dk.Client(config=config)
    except dk.AuthorizationError:
        pass
    else:
        raise RuntimeError("Missing actor accepted")
    if dk.Client(config=config, actor="warehouse:owner").actor != "warehouse:owner":
        raise RuntimeError("Unexpected named actor")


def inspect_handling() -> None:
    """Check policy and typed limits before any workspace or provider access."""
    policy = dk.DataRetentionPolicy.confidential().with_changes(evidence_excerpts=True)
    config = dk.ClientConfiguration(
        retention=policy,
        inference=dk.InferencePolicy(offline=True, call_timeout_seconds=950.0),
    )
    client = dk.Client(actor="warehouse:owner", config=config)
    snapshot = assert_type(client.inspect_configuration(), dk.ConfigurationReport)
    standalone = assert_type(snapshot.limits.call_timeout, dk.LimitRecord)
    compact = assert_type(snapshot.limits["discovery.call_timeout"], dk.LimitRecord)
    if (standalone.effective, compact.effective) != (950.0, 600.0):
        raise RuntimeError("The installed handoff and consolidation budgets disagree.")
    size = 25
    pages = assert_type(
        dk.inspect_limits(operation=dk.Model.list_review_cases, limit=size), dk.LimitReport
    )
    if pages.page_size.effective != size or not pages.page_size.explanation:
        raise RuntimeError("The installed consumer cannot inspect its page size.")
    if any(
        item.disposition == "permitted"
        for item in snapshot.retention
        if item.category in (dk.DataCategory.MODEL_REQUEST, dk.DataCategory.MODEL_RESPONSE)
    ):
        raise RuntimeError("A confidential client should not retain raw bodies.")


async def storage() -> None:
    """Initialize an explicit location and reopen the same project in another client."""
    path = Path("managed") / "projects.sqlite3"
    config = dk.ClientConfiguration(database=dk.SQLite(path=path))
    client = dk.Client(actor="warehouse:author", config=config)
    if {"sqlite3", "aiosqlite", "sqlalchemy", "psycopg"}.intersection(sys.modules):
        raise RuntimeError("SQLite configuration eagerly loaded persistence")
    inspection = await client.inspect_database()
    _ = assert_type(inspection, dk.DatabaseInspection)
    if inspection.status != "uninitialized" or path.parent.exists():
        raise RuntimeError("Inspection initialized an explicit location")
    try:
        _ = await client.list_projects()
    except dk.DatabaseCompatibilityError as error:
        if error.code != "database_uninitialized":
            raise
    else:
        raise RuntimeError("Explicit SQLite requires initialization")
    await client.initialize_database()
    if "psycopg" in sys.modules:
        raise RuntimeError("SQLite setup imported the optional PostgreSQL driver")
    project = await client.create_project(name="inventory")
    other = dk.Client(actor="warehouse:author", config=config)
    if (await other.get_project(name=project.name)).id != project.id:
        raise RuntimeError("Project identity changed on reopen")
    maintenance = dk.WorkspaceMaintenance(config=config, actor="warehouse:author")
    source = assert_type(await maintenance.inspect(), dk.WorkspaceInspection)
    if source.hold is not None or source.database.status != "ready":
        raise RuntimeError("The initialized workspace has unexpected restore metadata.")
    if (await other.inspect_database()).status != "ready" or not path.is_file():
        raise RuntimeError("The initialized location is unavailable")


if __name__ == "__main__":
    actor()
    inspect_handling()
    asyncio.run(storage())
