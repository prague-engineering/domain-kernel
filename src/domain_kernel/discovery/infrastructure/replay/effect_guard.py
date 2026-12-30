"""Durable exclusion of repeat sends with unresolved outcomes."""

from __future__ import annotations

from contextlib import asynccontextmanager
from typing import TYPE_CHECKING

from pydantic import TypeAdapter, ValidationError

from domain_kernel.discovery.application.errors.dispatch_denied_error import DispatchDeniedError
from domain_kernel.discovery.application.errors.dispatch_uncertain_error import (
    DispatchUncertainError,
)
from domain_kernel.discovery.application.errors.inference_error import InferenceError
from domain_kernel.discovery.application.errors.inference_timeout_error import InferenceTimeoutError
from domain_kernel.discovery.application.errors.replay_unavailable_error import (
    ReplayUnavailableError,
)
from domain_kernel.discovery.application.errors.truncated_response_error import (
    TruncatedResponseError,
)
from domain_kernel.discovery.infrastructure.replay.private_database import PrivateDatabase
from domain_kernel.discovery.infrastructure.workspace_inference_access import (
    WorkspaceInferenceAccess,
)
from domain_kernel.shared.domain.codecs.record_codec import RecordCodec
from domain_kernel.shared.hashing import Hashing
from domain_kernel.shared.json_value import JsonValue

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator
    from pathlib import Path

    from domain_kernel.discovery.application.requests.model_request import ModelRequest
    from domain_kernel.discovery.infrastructure.inference_access import InferenceAccess


class EffectGuard:
    """Exclude repeat sends across both the private journal and the shared workspace."""

    @staticmethod
    def _key(*, request: ModelRequest) -> str:
        """Bind the original logical run. A new run can have identical content."""
        # Exclude attempt ordinal, transport and timeout from this guard.
        # Checkpoint and exact replay identities remain independently versioned.
        frame = request.context_json
        if request.provider_stage and frame:
            try:
                context = TypeAdapter(dict[str, JsonValue]).validate_json(frame)
            except ValidationError:
                pass
            else:
                _ = context.pop("attempt", None)
                frame = Hashing.hash_json(value=context).value
        identity = (
            request.scope,
            request.request_id,
            request.provider_stage,
            request.instructions,
            frame,
            request.response_schema_json,
            tuple((part.text, part.evidence, part.is_table) for part in request.inputs),
            request.discovery_continuation,
            request.discovery_pending_concepts,
        )
        return Hashing.hash_json(value=RecordCodec.to_value(value=identity)).value

    @staticmethod
    def _reserve_local(*, path: Path, key: str) -> None:
        """Reserve the local marker or distinguish an earlier send from a setup refusal."""
        try:
            with PrivateDatabase.private_database(path=path, create=True) as db:
                _ = db.execute("CREATE TABLE IF NOT EXISTS uncertain (key TEXT PRIMARY KEY)")
                inserted = db.execute("INSERT OR IGNORE INTO uncertain VALUES (?)", (key,))
                if inserted.rowcount != 1:
                    raise DispatchUncertainError(
                        message="A provider attempt is unresolved. Reconcile it before retrying."
                    )
        except ReplayUnavailableError:
            # Only guard setup is inside this handler. No attempt has reached a provider.
            raise DispatchDeniedError(
                message="Restore the owner-only inference journal and directory before retrying."
            ) from None

    @staticmethod
    @asynccontextmanager
    async def effect_guard(
        *,
        access: InferenceAccess,
        request: ModelRequest,
        content: bytes | None = None,
        client_request_id: str | None = None,
    ) -> AsyncGenerator[None]:
        """Commit both reservations before handoff. Hold no transaction across provider I/O."""
        if access.state_directory is None:
            yield
            return
        path = access.state_directory / "dispatch.sqlite3"
        recorder = access.recorder if isinstance(access, WorkspaceInferenceAccess) else None
        if recorder is not None:
            await recorder.prepare(request=request, content=content)
            key = recorder.logical.id
        else:
            key = EffectGuard._key(request=request)
        attempt = None
        if isinstance(access, WorkspaceInferenceAccess):
            attempt = await access.reserve(
                request=request, key=key, content=content, client_request_id=client_request_id
            )
        resolved = False
        local = False
        try:
            EffectGuard._reserve_local(path=path, key=key)
            local = True
            yield
            resolved = True
        except (DispatchDeniedError, TruncatedResponseError) as error:
            if recorder is not None:
                await recorder.failed(error=error)
            resolved = True
            raise
        except InferenceError as error:
            if error.retryable:
                raise DispatchUncertainError(
                    message="A provider attempt is unresolved. Reconcile it before retrying."
                ) from None
            # Coordinated discovery needs an accepted reply, explicit refusal or truncation.
            # A generic failure carries no conclusive disposition, even without retries.
            resolved = recorder is None and not isinstance(
                error, (DispatchUncertainError, InferenceTimeoutError)
            )
            raise
        finally:
            if resolved and local:
                with PrivateDatabase.private_database(path=path, create=True) as db:
                    _ = db.execute("DELETE FROM uncertain WHERE key=?", (key,))
            if resolved and attempt is not None and isinstance(access, WorkspaceInferenceAccess):
                await access.resolve(attempt=attempt)
