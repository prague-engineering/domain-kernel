"""Workspace-private keys for new discovery records and keyed response journals."""

from __future__ import annotations

import re
import secrets
from typing import TYPE_CHECKING
from uuid import uuid4

from pydantic import TypeAdapter

from domain_kernel.discovery.application.value_objects.execution_key import ExecutionKey
from domain_kernel.discovery.infrastructure.replay.private_database import PrivateDatabase
from domain_kernel.shared.errors.stale_state_error import StaleStateError

if TYPE_CHECKING:
    from pathlib import Path

_KEY_BYTES = 32


class ReceiptKeys:
    """Only new work may initialize the private store. Reads never create a replacement."""

    @staticmethod
    def load(*, root: Path | None, create: bool, version: str | None = None) -> ExecutionKey:
        """Load the retained version, separately from any workspace or response payload."""
        if root is None:
            raise StaleStateError(message="Select the private discovery key directory.")
        with PrivateDatabase.private_database(
            path=root / "receipt-key.sqlite3", create=create, journal=False
        ) as db:
            if create:
                _ = db.execute("BEGIN IMMEDIATE")
                _ = db.execute(
                    """CREATE TABLE IF NOT EXISTS receipt_key
                       (id INTEGER PRIMARY KEY CHECK(id=1), version TEXT, secret BLOB)"""
                )
                _ = db.execute(
                    "INSERT OR IGNORE INTO receipt_key VALUES (1, ?, ?)",
                    (uuid4().hex, secrets.token_bytes(_KEY_BYTES)),
                )
            identifier, secret = TypeAdapter(tuple[str, bytes]).validate_python(
                db.execute("SELECT version,secret FROM receipt_key WHERE id=1").fetchone(),
                strict=True,
            )
        if (
            len(secret) != _KEY_BYTES
            or not re.fullmatch(r"[a-f0-9]{32}", identifier)
            or version not in (None, identifier)
        ):
            raise StaleStateError(message="Restore the original private discovery key.")
        return ExecutionKey(version=identifier, secret=secret)
