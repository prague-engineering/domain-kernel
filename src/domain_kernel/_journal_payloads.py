"""Version-checked journal operations over the same files used for replay."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

from pydantic import TypeAdapter

from domain_kernel.data_handling import DataAction, DataCategory
from domain_kernel.discovery.application.errors.replay_unavailable_error import (
    ReplayUnavailableError,
)
from domain_kernel.discovery.infrastructure.langgraph_gateway import LangGraphDiscoveryGateway
from domain_kernel.discovery.infrastructure.local_replay_gateway import LocalReplayGateway
from domain_kernel.discovery.infrastructure.replay.journal_reply import JournalReply
from domain_kernel.discovery.infrastructure.replay.private_database import PrivateDatabase
from domain_kernel.retained_data import PayloadReference, RemovalCapability, RetainedItem
from domain_kernel.shared.errors.stale_state_error import StaleStateError
from domain_kernel.shared.hashing import Hashing
from domain_kernel.sources.domain.identifiers.source_id import SourceId
from domain_kernel.sources.domain.identifiers.source_revision_id import SourceRevisionId

if TYPE_CHECKING:
    import sqlite3
    from pathlib import Path

    from domain_kernel.discovery.application.results.model_response import ModelResponse
    from domain_kernel.discovery.infrastructure.inference_access import InferenceAccess
    from domain_kernel.projects.domain.identifiers.project_id import ProjectId
    from domain_kernel.sources.domain.models import SourceRevision


_ROWS = TypeAdapter(list[tuple[str, str, str, str, int, int]])
_FILES = (
    "stages.sqlite3",
    "stage-routes.sqlite3",
    "schema-stages.sqlite3",
    "endpoint-decisions.sqlite3",
)


@dataclass(frozen=True, kw_only=True)
class Journal:
    """Only configured paths can participate. An opaque binding detects store substitution."""

    path: Path
    name: str
    access: InferenceAccess
    readable: bool

    @property
    def location(self) -> str:
        """Name the logical journal, binding it to its private store."""
        return (
            self.name + "@" + Hashing.hash_bytes(content=str(self.path.absolute()).encode()).value
        )

    def inventory(
        self, *, project: ProjectId, revision: SourceRevision | None, run: str | None
    ) -> tuple[RetainedItem, ...]:
        """Never fetch a request or response body to locate its metadata."""
        correlation = None if run is None else Hashing.hash_json(value=run).value
        if not self.path.exists():
            return ()
        with PrivateDatabase.private_database(path=self.path, create=False) as db:
            if not db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='citations'"
            ).fetchone():
                return ()
            rows = _ROWS.validate_python(
                db.execute(
                    """
                SELECT c.source,c.revision,r.key,coalesce(r.digest,''),
                       r.payload IS NOT NULL,a.request IS NOT NULL
                FROM citations c JOIN responses r USING(key) JOIN captures a USING(key)
                WHERE c.project=? AND (? IS NULL OR a.run=?)
                    AND (? IS NULL OR (c.source=? AND c.revision=?))
                ORDER BY r.key,c.source,c.revision""",
                    (
                        project.value,
                        correlation,
                        correlation,
                        None if revision is None else 1,
                        revision.source_id.value if revision else None,
                        revision.revision_id.value if revision else None,
                    ),
                ).fetchall(),
                strict=True,
            )
        items: list[RetainedItem] = []
        for source, identity, key, version, response, request in rows:
            for category, available in (
                (DataCategory.MODEL_RESPONSE, response),
                (DataCategory.MODEL_REQUEST, request),
            ):
                if available:
                    items.append(
                        RetainedItem(
                            reference=PayloadReference(
                                project_id=project,
                                source_id=SourceId(value=source),
                                revision_id=SourceRevisionId(value=identity),
                                category=category,
                                location=self.location,
                                key=key,
                                version=key if category is DataCategory.MODEL_REQUEST else version,
                            ),
                            removal_capability=RemovalCapability.REMOVABLE,
                            explanation=(
                                "Removing the journal body affects every citation of "
                                "this exact request. Fingerprints remain."
                            ),
                        )
                    )
        return tuple(items)

    @staticmethod
    def _available(*, db: sqlite3.Connection, target: PayloadReference) -> bool:
        row = TypeAdapter(tuple[str | None, int, int] | None).validate_python(
            db.execute(
                """SELECT digest,payload IS NOT NULL,request IS NOT NULL FROM responses
                JOIN citations USING(key) JOIN captures USING(key)
                WHERE key=? AND project=? AND source=? AND revision=?""",
                (
                    target.key,
                    target.project_id.value,
                    target.source_id.value,
                    target.revision_id.value,
                ),
            ).fetchone(),
            strict=True,
        )
        if row is not None:
            digest, reply, request = row
            if target.category is DataCategory.MODEL_RESPONSE and digest == target.version:
                return bool(reply)
            if target.category is DataCategory.MODEL_REQUEST and target.version == target.key:
                return bool(request)
        raise StaleStateError(message="Reinspect the journal and restore its original binding.")

    def available(self, *, target: PayloadReference) -> bool:
        """Verify the exact structural receipt even if the body disappeared."""
        with PrivateDatabase.private_database(path=self.path, create=False) as db:
            return self._available(db=db, target=target)

    def remove(self, *, target: PayloadReference) -> None:
        """Atomically commit unavailability and drop only the selected column."""
        with PrivateDatabase.private_database(path=self.path, create=False, write=True) as db:
            _ = db.execute("BEGIN IMMEDIATE")
            if not self._available(db=db, target=target):
                return
            if target.category is DataCategory.MODEL_RESPONSE:
                _ = db.execute(
                    "UPDATE responses SET payload=NULL WHERE key=? AND digest=?",
                    (target.key, target.version),
                )
            elif target.category is DataCategory.MODEL_REQUEST:
                _ = db.execute("UPDATE captures SET request=NULL WHERE key=?", (target.key,))
            else:
                raise StaleStateError

    def discard_rejected(self, *, entry: str, digest: str) -> None:
        """Clear a rejected capture only while its exact entry and version still match."""
        if self.path.exists():
            with PrivateDatabase.private_database(path=self.path, create=False, write=True) as db:
                _ = db.execute(
                    "UPDATE responses SET payload=NULL WHERE key=? AND digest=?", (entry, digest)
                )

    def replay(self, *, target: PayloadReference) -> ModelResponse:
        """Read a scoped payload without constructing or invoking any delegate."""
        if (
            not self.readable
            or target.category is not DataCategory.MODEL_RESPONSE
            or not self.access.allows(
                action=DataAction.READ, category=target.category, reference=target.key
            )
        ):
            raise ReplayUnavailableError(
                message="Authorize the retained reply and enable retain_responses."
            )
        with PrivateDatabase.private_database(path=self.path, create=False) as db:
            row = TypeAdapter(tuple[bytes] | None).validate_python(
                db.execute(
                    """SELECT payload FROM responses JOIN citations USING(key)
                WHERE key=? AND digest=? AND project=? AND source=? AND revision=?
                    AND payload IS NOT NULL""",
                    (
                        target.key,
                        target.version,
                        target.project_id.value,
                        target.source_id.value,
                        target.revision_id.value,
                    ),
                ).fetchone(),
                strict=True,
            )
            if row is None:
                raise ReplayUnavailableError(
                    message="The exact response is unavailable. No provider was called."
                )
        return JournalReply.restore(
            entry=target.key,
            root=self.access.state_directory,
            digest=target.version,
            payload=row[0],
        )


def journals(*, gateway: object) -> tuple[Journal, ...]:
    """Discover nested managed stores from the configured graph, never a caller path."""
    if type(gateway) is LocalReplayGateway:
        return (
            Journal(
                path=gateway.path,
                name="responses",
                access=gateway.access,
                readable=gateway.retain_responses,
            ),
            *journals(gateway=gateway.gateway),
        )
    if type(gateway) is LangGraphDiscoveryGateway:
        direct = tuple(
            Journal(
                path=gateway.directory / name,
                name=name,
                access=gateway.access,
                readable=gateway.retain_responses,
            )
            for name in _FILES
        )
        nested = tuple(
            j
            for child in (gateway.gateway, *(r.gateway for r in gateway.stage_routes.values()))
            for j in journals(gateway=child)
        )
        return direct + nested
    return ()
