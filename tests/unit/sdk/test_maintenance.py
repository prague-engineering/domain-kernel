"""Exercise deterministic maintenance admission before any staging operation."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from typing import TYPE_CHECKING

import pytest

import domain_kernel as dk
from domain_kernel.maintenance.contracts import Location
from domain_kernel.maintenance.inventory import validate_origin
from domain_kernel.maintenance.storage import separate
from domain_kernel.shared.infrastructure.persistence.restoration import Change, encode

if TYPE_CHECKING:
    from pathlib import Path


@pytest.mark.parametrize(
    "name",
    [
        "projects.db-wal",
        "projects.db-SHM",
        "projects.db-journal",
        ".dk-backup",
        ".dk-install",
        ".dk-pending-private",
    ],
)
def test_protected_sibling_precedes_staging(tmp_path: Path, name: str) -> None:
    origin = dk.WorkspaceOrigin(
        database=Location(path=str(tmp_path / "projects.db"), device=1, inode=1),
        stores=(),
        inventory="selected",
        identity="bound",
    )
    with pytest.raises(dk.MaintenanceError, match="separate unused"):
        _ = separate(destination=tmp_path / name, origin=origin)
    assert not list(tmp_path.iterdir())
    assert separate(destination=tmp_path / "archive", origin=origin).path == str(tmp_path)


def test_private_origin_and_diagnostics_do_not_echo_coordinates(tmp_path: Path) -> None:
    root = Location(path=str(tmp_path / "private-depot"), device=1, inode=1)
    origin = dk.WorkspaceOrigin(
        database=root, stores=(("warehouse", root),), inventory="rows", identity="wrong"
    )
    receipt = dk.BackupReceipt(origin=origin, snapshot="first", manifest="sealed")
    with pytest.raises(dk.MaintenanceError) as failure:
        validate_origin(replace(origin, database=replace(root, inode=2)))
    assert failure.value.code == "integrity"
    assert "private-depot" not in repr(receipt)
    assert "private-depot" not in str(failure.value)
    assert "private-depot" not in repr(root)
    assert dk.MaintenanceError(reason=root.path).code == "integrity"


@pytest.mark.asyncio
async def test_remote_settings_are_refused_without_secret_resolution(tmp_path: Path) -> None:
    config = dk.ClientConfiguration.model_validate(
        {
            "base_dir": tmp_path,
            "database": {"type": "postgresql", "dsn": {"env": "UNSET_PRIVATE_TEST_DSN"}},
        }
    )
    with pytest.raises(dk.MaintenanceError, match="local SQLite"):
        _ = await dk.WorkspaceMaintenance(config=config).inspect()
    assert not await asyncio.to_thread(lambda: list(tmp_path.iterdir()))


def test_malformed_origin_does_not_log_private_input(recwarn: pytest.WarningsRecorder) -> None:
    root = Location(path="/store", device=1, inode=1)
    origin = dk.WorkspaceOrigin(database=root, stores=(), inventory="rows", identity="wrong")
    object.__setattr__(root, "device", "private-depot")
    with pytest.raises(dk.MaintenanceError) as failure:
        validate_origin(origin)
    assert "private-depot" not in str(failure.value)
    assert not recwarn.list


def test_malformed_resolution_does_not_log_private_input(recwarn: pytest.WarningsRecorder) -> None:
    work = dk.WorkBinding(
        destination="copy", actor="user", intent="job", authority="grant", revision=1
    )
    decision = dk.ReconciliationDecision(
        identity="one",
        origin="depot",
        snapshot="first",
        work=work,
        later="accounted",
        unknown="excluded",
    )
    object.__setattr__(decision, "later", "private-depot")
    item = Change(
        action="decision",
        destination="copy",
        version=2,
        actor="user",
        binding=work,
        decision=decision,
    )
    with pytest.raises(dk.MaintenanceError) as failure:
        _ = encode(item)
    assert "private-depot" not in str(failure.value)
    assert not recwarn.list
