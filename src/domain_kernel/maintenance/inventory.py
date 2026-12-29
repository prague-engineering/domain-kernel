"""Measure WS-1 through the existing reader, then select only committed artifacts."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from dataclasses import dataclass, replace
from hashlib import sha256
from pathlib import Path
from typing import TYPE_CHECKING

from pydantic import TypeAdapter

from domain_kernel.configuration import DocumentCopyPolicy
from domain_kernel.data_handling import DataCategory
from domain_kernel.discovery.domain.snapshots.discovery_run import DiscoveryRun
from domain_kernel.maintenance.contracts import MaintenanceError, WorkspaceOrigin, WorkspaceTarget
from domain_kernel.maintenance.storage import digest, location, store_file
from domain_kernel.modeling.domain.portable.bundle import DomainModelBundle
from domain_kernel.retained_data import RemovalPlan
from domain_kernel.shared.domain.entities.artifact import Artifact
from domain_kernel.shared.hashing import Hashing
from domain_kernel.shared.identifiers.content_hash import ContentHash
from domain_kernel.shared.infrastructure.persistence.schema_metadata import SchemaMetadata
from domain_kernel.shared.infrastructure.persistence.stored_records import StoredRecords
from domain_kernel.shared.infrastructure.persistence.workspace_format import (
    GENERATION,
    RECORD_VERSIONS,
    RESTORATION,
    SQLITE_SCHEMA,
)
from domain_kernel.sources.application.service import original_key
from domain_kernel.sources.domain.models import FileOrigin, SourceRevision
from domain_kernel.sources.infrastructure.filesystem_store import (
    FilesystemArtifactStore,
    FilesystemOriginalStore,
)

if TYPE_CHECKING:
    from collections.abc import Iterable

    from domain_kernel.shared.infrastructure.persistence.restoration import History

type Stores = tuple[tuple[str, Path], ...]
type FileSet = tuple[tuple[int, str, str], ...]
type Pin = tuple[str, str, str, str, str]
type VersionedStore = tuple[str, str]


@dataclass(frozen=True, slots=True, kw_only=True)
class Inventory:
    """Compare typed logical row sets independently of SQLite page placement."""

    families: tuple[tuple[str, int], ...]
    copies: DocumentCopyPolicy
    records: tuple[tuple[str, int, str], ...]
    pins: tuple[Pin, ...]
    bundles: tuple[tuple[str, str], ...]
    files: FileSet
    absent: tuple[tuple[str, str, str], ...]
    limitations: tuple[str, ...]
    stores: tuple[VersionedStore, ...]
    history: tuple[str, ...]

    def digest(self) -> str:
        """Bind every inventory field in the independent source receipt."""
        return Hashing.hash_bytes(content=_INVENTORY.dump_json(self)).value


@dataclass(frozen=True, slots=True, kw_only=True)
class Manifest:
    """Bind the physical backup and its exact interpretation independently."""

    target: WorkspaceTarget
    origin: str
    snapshot: str
    image: str
    inventory: Inventory


MANIFEST_CODEC = TypeAdapter(Manifest)
_INVENTORY = TypeAdapter(Inventory)
_ORIGIN = TypeAdapter(WorkspaceOrigin)
_BLOB = TypeAdapter(tuple[bytes])
_ROW = TypeAdapter(tuple[bytes | str | int | None, ...])
_PLAN = TypeAdapter(RemovalPlan)
_FILES = TypeAdapter(tuple[str, str, str, str | None, str, str | None, str])

_PIN = TypeAdapter(tuple[str, str, str, str, str])
_LIMITS = (
    "Only committed managed filesystem originals and exports are included.",
    "Upstream sources, private inference journals, host keys and credentials are excluded.",
    "Historical retained data may remain. Apply the host removal policy before selection.",
)


def compatibility() -> WorkspaceTarget:
    """Report one registered stable reader combination without implicit conversion."""
    return WorkspaceTarget(
        generation=GENERATION,
        schema_version=SQLITE_SCHEMA,
        families=tuple(sorted((*RECORD_VERSIONS, RESTORATION))),
        wire="2.0",
    )


def identify(*, database: Path, stores: Stores, inventory: Inventory) -> WorkspaceOrigin:
    """Keep local paths in the independent receipt, outside the manifest."""
    origin = WorkspaceOrigin(
        database=location(database, file=True),
        stores=tuple((name, location(root, absent=True)) for name, root in stores),
        inventory=inventory.digest(),
        identity="",
    )
    return replace(origin, identity=Hashing.hash_bytes(content=_ORIGIN.dump_json(origin)).value)


def validate_origin(origin: WorkspaceOrigin, /) -> None:
    """Verify every private coordinate without resolving offline paths."""
    try:
        data = _ORIGIN.dump_json(replace(origin, identity=""), warnings="error")
    except ValueError:
        raise MaintenanceError(reason="integrity") from None
    if origin.identity != Hashing.hash_bytes(content=data).value:
        raise MaintenanceError(reason="integrity")


def _query(db: sqlite3.Connection, statement: str, /) -> Iterable[object]:
    # Rows are untrusted until their column contracts below have validated them.
    return db.execute(statement)


def _rows(*, database: sqlite3.Connection, table: str) -> tuple[str, int, str]:
    # Only the SDK-owned table names from SchemaMetadata reach this query.
    values: list[bytes] = []
    for raw in _query(database, f'SELECT * FROM "{table}"'):  # noqa: S608 - trusted registry names
        row = _ROW.validate_python(raw, strict=True)
        values.append(
            sha256(
                _ROW.dump_json(
                    tuple(sha256(v).hexdigest() if isinstance(v, bytes) else v for v in row)
                )
                + bytes(isinstance(v, bytes) for v in row)
            ).digest()
        )
    return table, len(values), sha256(b"".join(sorted(values))).hexdigest()


def _settled(db: sqlite3.Connection, /) -> None:
    if (
        db.execute("""SELECT 1 FROM dk_operation WHERE lease_token IS NOT NULL
       OR operation='pending_model_dispatch' LIMIT 1""").fetchone()
        or db.execute(
            """SELECT 1 FROM dk_audit a WHERE outcome='started' AND action!='discover'
        AND NOT EXISTS
        (SELECT 1 FROM dk_audit b WHERE b.parent_id=a.id AND b.action=a.action
         AND b.outcome IN ('succeeded','failed','blocked')) LIMIT 1"""
        ).fetchone()
        or db.execute("SELECT 1 FROM dk_extraction WHERE result IS NULL LIMIT 1").fetchone()
    ):
        raise MaintenanceError(reason="busy")
    for row in _query(db, "SELECT content FROM dk_discovery_run"):
        run = StoredRecords.decode(
            content=_BLOB.validate_python(row, strict=True)[0], expected=DiscoveryRun
        )
        if run.outcome() is None:
            raise MaintenanceError(reason="busy")


def _references(
    *, db: sqlite3.Connection, scopes: tuple[VersionedStore, ...]
) -> dict[tuple[str, str], Artifact]:
    required: dict[tuple[str, str], Artifact] = {}
    names = {scope: name for name, scope in scopes}
    for row in _query(
        db,
        """SELECT a.action,a.project_id,coalesce(e.kind,''),e.identity,
        coalesce(e.store,''),a.reason,coalesce(e.content_hash,'')
        FROM dk_audit a LEFT JOIN dk_audit_effect e ON a.number=e.event AND e."group"='after'
        AND e.kind IN ('artifact','artifact-record')
        WHERE a.outcome='succeeded' AND a.action IN (
        'copy_source_original','export','remove_retained_data')
        ORDER BY a.number""",
    ):
        action, project, kind, identity, store, reason, content_hash = _FILES.validate_python(
            row, strict=True
        )
        if action == "remove_retained_data":
            plan = _PLAN.validate_json(reason or "", strict=True)
            for target in plan.targets:
                if target.category is DataCategory.ORIGINAL:
                    if target.project_id.value != project or target.key not in names:
                        raise MaintenanceError(reason="integrity")
                    key = original_key(
                        project_id=target.project_id,
                        digest=ContentHash(value=target.revision_id.value),
                    )
                    _ = required.pop((names[target.key], key), None)
            continue
        if not identity or kind != "artifact-record":
            raise MaintenanceError(reason="integrity")
        item = StoredRecords.decode(content=identity, expected=Artifact)
        if (
            item.project_id.value != project
            or item.store != store
            or item.content_hash.value != content_hash
            or ((action == "copy_source_original") != (item.model_id is None))
        ):
            raise MaintenanceError(reason="integrity")
        if required.setdefault((store, item.key), item) != item:
            raise MaintenanceError(reason="integrity")
    return required


def _artifacts(
    *,
    db: sqlite3.Connection,
    stores: Stores,
    scopes: tuple[VersionedStore, ...],
    policies: tuple[DocumentCopyPolicy, DocumentCopyPolicy],
) -> tuple[FileSet, tuple[tuple[str, str, str], ...]]:
    required = _references(db=db, scopes=scopes)
    absent: list[tuple[str, str, str]] = []
    originals: dict[tuple[str, str], int] = {}
    for row in _query(db, "SELECT data FROM dk_source_revision"):
        revision = StoredRecords.decode(
            content=_BLOB.validate_python(row, strict=True)[0], expected=SourceRevision
        )
        if not isinstance(revision.origin, FileOrigin):
            continue
        project = revision.project_id
        content = revision.revision_id.value
        originals[project.value, content] = revision.byte_length
        key = original_key(project_id=project, digest=ContentHash(value=content))
        if not any((name, key) in required for name, _ in stores):
            absent.append((project.value, revision.source_id.value, content))
    if absent and DocumentCopyPolicy.AUTOMATIC in policies:
        raise MaintenanceError(reason="retention")
    if DocumentCopyPolicy.PROHIBITED in policies and any(
        a.model_id is None for a in required.values()
    ):
        raise MaintenanceError(reason="retention")
    return _required_files(stores=stores, required=required, originals=originals), tuple(
        sorted(absent)
    )


def _required_files(
    *,
    stores: Stores,
    required: dict[tuple[str, str], Artifact],
    originals: dict[tuple[str, str], int],
) -> FileSet:
    files: set[tuple[int, str, str]] = set()
    for artifact in required.values():
        store = artifact.store
        index = next((i for i, (name, _) in enumerate(stores) if name == store), None)
        if index is None:
            raise MaintenanceError(reason="unsupported")
        root = stores[index][1]
        key = artifact.key
        expected = artifact.content_hash.value
        path = store_file(root=root, key=key)
        if digest(path) != expected:
            raise MaintenanceError(reason="integrity")
        files.add((index, key, expected))
        if artifact.model_id is None:
            if (
                key != original_key(project_id=artifact.project_id, digest=artifact.content_hash)
                or originals.get((artifact.project_id.value, expected)) != path.stat().st_size
            ):
                raise MaintenanceError(reason="integrity")
            continue
        if (
            not FilesystemArtifactStore(root=root, name=store).verify(artifact=artifact)
            or not artifact.provider_version
        ):
            raise MaintenanceError(reason="integrity")
        files.add((index, ".domain-kernel-artifact-metadata/" + key, artifact.provider_version))
        companion = artifact.semantic
        if companion is not None and companion.manifest is not None:
            files.add(
                (
                    index,
                    str(Path(key).with_name(companion.manifest_filename)),
                    companion.manifest_hash.value,
                )
            )
    return tuple(sorted(files))


def _bundles(db: sqlite3.Connection, /) -> tuple[tuple[str, str], ...]:
    results: list[tuple[str, str]] = []
    for row in _query(db, "SELECT data FROM dk_bundle"):
        bundle = StoredRecords.decode(
            content=_BLOB.validate_python(row, strict=True)[0], expected=DomainModelBundle
        )
        payload = bundle.serialize()
        _ = DomainModelBundle.deserialize(payload=payload)
        results.append((bundle.content_hash.value, Hashing.hash_bytes(content=payload).value))
    return tuple(sorted(results))


def measure(  # noqa: PLR0913 - Separate captured and installed history from physical store roots.
    *,
    image: Path,
    stores: Stores,
    history: History,
    policy: DocumentCopyPolicy,
    restored: bool = False,
    captured: Inventory | None = None,
) -> Inventory:
    """Read only a validated private image. The caller excludes writers throughout."""
    original_policy = policy if captured is None else captured.copies
    bindings = (
        captured.stores
        if captured is not None
        else tuple(
            (name, FilesystemOriginalStore(root=root, name=name).provider_scope)
            for name, root in stores
        )
    )
    with closing(sqlite3.connect(database=image.as_uri() + "?mode=ro", uri=True)) as db:
        _ = db.execute("PRAGMA trusted_schema=OFF")
        _ = db.execute("BEGIN")
        _settled(db)
        files, absent = _artifacts(
            db=db,
            stores=stores,
            scopes=(*bindings, *history.scopes),
            policies=(original_policy, policy),
        )
        pins = tuple(
            sorted(
                _PIN.validate_python(row, strict=True)
                for row in _query(
                    db,
                    """SELECT project_id,model_id,source_model_id,version,content_hash
            FROM dk_model_dependency
            UNION ALL SELECT project_id,model_id,source_model_id,version,content_hash
            FROM dk_model_baseline
            UNION ALL SELECT project_id,model_id,key,version,content_hash
            FROM dk_model_pack_selection""",
                )
            )
        )
        prior = history.digests[:-1] if restored else history.digests
        return Inventory(
            copies=original_policy,
            families=compatibility().families if prior else RECORD_VERSIONS,
            records=tuple(
                _rows(database=db, table=table)
                for table in sorted(SchemaMetadata.workspace().tables)
            ),
            pins=pins,
            bundles=_bundles(db),
            files=files,
            absent=absent,
            limitations=_LIMITS,
            stores=bindings,
            history=prior,
        )
