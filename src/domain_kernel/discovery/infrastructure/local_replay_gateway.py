"""Private, local provider response journal for offline validation and recovery."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, override

from pydantic import TypeAdapter

from domain_kernel.data_handling import DataAction, DataCategory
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
from domain_kernel.discovery.application.policies.attempt_policy import AttemptPolicy
from domain_kernel.discovery.application.protocols.model_gateway import ModelGateway
from domain_kernel.discovery.application.protocols.schema_discovery_gateway import (
    SchemaDiscoveryGateway,
)
from domain_kernel.discovery.application.results.truncated_response import TruncatedResponse
from domain_kernel.discovery.infrastructure.decisions.gateway import Gateway
from domain_kernel.discovery.infrastructure.gateway_options import GatewayOptions
from domain_kernel.discovery.infrastructure.host_managed_gateway import HostManagedGateway
from domain_kernel.discovery.infrastructure.inference_access import InferenceAccess
from domain_kernel.discovery.infrastructure.litellm_gateway import LiteLLMGateway
from domain_kernel.discovery.infrastructure.managed_gateway import ManagedInferenceGateway
from domain_kernel.discovery.infrastructure.replay.journal_reply import JournalReply
from domain_kernel.discovery.infrastructure.replay.private_database import PrivateDatabase
from domain_kernel.discovery.infrastructure.replay.request_identity import RequestIdentity
from domain_kernel.discovery.infrastructure.replay.timed_out_response import _TimedOutResponse
from domain_kernel.discovery.infrastructure.workspace_inference_access import (
    WorkspaceInferenceAccess,
)
from domain_kernel.shared.canonical_json import CanonicalJson
from domain_kernel.shared.domain.codecs.record_codec import RecordCodec
from domain_kernel.shared.hashing import Hashing
from domain_kernel.shared.validators.runtime_type_validation import RuntimeTypeValidation
from domain_kernel.shared.validators.text_validation import TextValidation

if TYPE_CHECKING:
    import sqlite3
    from pathlib import Path

    from domain_kernel.discovery.application.requests.model_request import ModelRequest
    from domain_kernel.discovery.application.results.model_response import ModelResponse
    from domain_kernel.discovery.application.services.request_recorder import RequestRecorder
    from domain_kernel.discovery.domain.value_objects.capture_reference import CaptureReference


@dataclass(frozen=True, kw_only=True)
class LocalReplayGateway(GatewayOptions, ModelGateway):
    """Record with a provider, or replay an exact request when no provider is supplied."""

    path: Path
    profile: str
    gateway: ModelGateway | None = field(default=None, repr=False)
    retain_responses: bool = False
    access: InferenceAccess = field(default_factory=InferenceAccess, repr=False)
    max_attempts: int = 1

    def __post_init__(self) -> None:
        """Require a stable profile for all parameters that can change provider output."""
        TextValidation.require_text(value=self.profile, field="Versioned provider configuration")
        RuntimeTypeValidation.require_exact(
            value=self.max_attempts, expected=int, field="Provider attempts"
        )
        RuntimeTypeValidation.require_exact(
            value=self.retain_responses, expected=bool, field="Response retention"
        )
        if self.max_attempts < 1:
            raise ValueError("Allow at least one provider attempt.")

    @property
    def supports_schema_discovery(self) -> bool:
        """Allow exact offline replay or pass through a compatible provider."""
        return self.gateway is None or (
            isinstance(self.gateway, SchemaDiscoveryGateway)
            and self.gateway.supports_schema_discovery
        )

    def _reserve(self, *, key: str, request: ModelRequest) -> ModelResponse | None:
        """Read metadata before touching sensitive columns. Never recreate an offline journal."""
        with PrivateDatabase.private_database(
            path=self.path, create=self.gateway is not None
        ) as connection:
            _ = connection.execute("BEGIN" if self.gateway is None else "BEGIN IMMEDIATE")
            row = TypeAdapter(tuple[str | None, int] | None).validate_python(
                connection.execute(
                    "SELECT digest, payload IS NOT NULL FROM responses WHERE key=?", (key,)
                ).fetchone(),
                strict=True,
            )
            match row:
                case None:
                    if self.gateway is None:
                        raise ReplayUnavailableError(
                            message="No exact response in the local replay journal."
                        )
                    if isinstance(self.access, WorkspaceInferenceAccess) and self.access.recorder:
                        self._authorize_capture(key=key)
                    else:
                        self._capture(connection=connection, key=key, request=request)
                    return None
                case (None, _) | ("cancelled", _):
                    raise DispatchUncertainError(
                        message="A provider attempt is unresolved. Reconcile it before retrying."
                    )
                case (str(), 0):
                    raise ReplayUnavailableError(
                        message=(
                            "Only the response fingerprint was retained. Exact "
                            "replay is unavailable."
                        )
                    )
                case (str() as digest, 1):
                    pass
                case _:
                    raise ReplayUnavailableError(
                        message="Inspect the damaged local response journal."
                    )
            if not self.retain_responses or not self.access.allows(
                action=DataAction.READ, category=DataCategory.MODEL_RESPONSE, reference=key
            ):
                raise ReplayUnavailableError(
                    message="Authorize this read and enable retain_responses."
                )
            payload = TypeAdapter(bytes).validate_python(
                connection.execute("SELECT payload FROM responses WHERE key=?", (key,)).fetchone()[
                    0
                ],
                strict=True,
            )
        return JournalReply.restore(
            entry=key, root=self.access.state_directory, digest=digest, payload=payload
        )

    @staticmethod
    def _body(request: ModelRequest) -> bytes:
        """Capture exactly the request that was authorized at this journal."""
        return CanonicalJson.encode(
            value=RecordCodec.to_value(value=(request.request_id, RequestIdentity.fields(request)))
        )

    def _authorize_capture(self, *, key: str) -> None:
        """Check storage rights before reserving work and again at the actual write."""
        if self.retain_responses and not self.access.may_capture(reference=key):
            raise DispatchDeniedError(
                message="Enable model_responses and grant retention, or disable retain_responses."
            )
        if self.access.requests and not self.access.allows(
            action=DataAction.RETAIN, category=DataCategory.MODEL_REQUEST, reference=key
        ):
            raise DispatchDeniedError(
                message="Authorize request capture or disable model_requests."
            )

    def _commit_capture(self, *, key: str, request: ModelRequest) -> None:
        """Reserve only after the workspace reservation and never replace a concurrent entry."""
        with PrivateDatabase.private_database(path=self.path, create=True) as db:
            _ = db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM responses WHERE key=?", (key,)).fetchone():
                raise DispatchUncertainError(message="Reconcile the changed local journal.")
            self._capture(connection=db, key=key, request=request)

    def _capture(self, *, connection: sqlite3.Connection, key: str, request: ModelRequest) -> None:
        """Reserve new work with only the structural identity and separately approved inputs."""
        self._authorize_capture(key=key)
        body = self._body(request) if self.access.requests else None
        _ = connection.execute("INSERT INTO responses(key) VALUES (?)", (key,))
        _ = connection.execute(
            """CREATE TABLE IF NOT EXISTS captures
               (key TEXT PRIMARY KEY, actor TEXT, run TEXT, request BLOB)"""
        )
        _ = connection.execute(
            "INSERT INTO captures VALUES (?,?,?,?)",
            (
                key,
                self.access.actor,
                Hashing.hash_json(value=request.request_id.partition("/")[0]).value,
                body,
            ),
        )
        _ = connection.execute(
            """CREATE TABLE IF NOT EXISTS citations (key TEXT, project TEXT,
               source TEXT, revision TEXT, PRIMARY KEY(key,project,source,revision))"""
        )
        _ = connection.executemany(
            "INSERT OR IGNORE INTO citations VALUES (?,?,?,?)",
            (
                (
                    key,
                    citation.source.project_id.value,
                    citation.source.source_id.value,
                    citation.source.revision_id.value,
                )
                for item in request.inputs
                for citation in item.evidence
            ),
        )

    def _finish(
        self, *, key: str, response: ModelResponse | TruncatedResponse | _TimedOutResponse
    ) -> None:
        """Never persist a body without a fresh, independent storage decision."""
        payload = JournalReply.codec.dump_json(response)
        observer = (
            self.access.recorder if isinstance(self.access, WorkspaceInferenceAccess) else None
        )
        digest = (
            Hashing.hash_bytes(content=payload).value
            if observer is None
            else JournalReply.digest(key=observer.writer.key, entry=key, payload=payload)
        )
        retain = self.retain_responses and self.access.may_capture(reference=key)
        with PrivateDatabase.private_database(path=self.path, create=True) as connection:
            changed = connection.execute(
                "UPDATE responses SET digest=?, payload=? WHERE key=? AND digest IS NULL",
                (digest, payload if retain else None, key),
            )
            if changed.rowcount != 1:
                raise DispatchUncertainError(
                    message="Reconcile the missing journal reservation before retrying."
                )
        if self.retain_responses and not retain:
            raise ReplayUnavailableError(
                message="Response storage permission changed. Only the fingerprint is available."
            )

    def _release_unsent(self, *, key: str) -> None:
        """Release only provably unused reservations."""
        with PrivateDatabase.private_database(path=self.path, create=True) as connection:
            deleted = connection.execute(
                "DELETE FROM responses WHERE key=? AND digest IS NULL", (key,)
            )
            if deleted.rowcount == 1:
                _ = connection.execute("DELETE FROM citations WHERE key=?", (key,))
                _ = connection.execute("DELETE FROM captures WHERE key=?", (key,))

    async def _lookup(self, *, key: str, request: ModelRequest) -> ModelResponse | None:
        """Drain a cancelled reservation before releasing its unused journal entry."""
        reservation = asyncio.create_task(
            asyncio.to_thread(self._reserve, key=key, request=request)
        )
        try:
            return await asyncio.shield(reservation)
        except asyncio.CancelledError:
            try:
                if await reservation is None and not (
                    isinstance(self.access, WorkspaceInferenceAccess) and self.access.recorder
                ):
                    await asyncio.to_thread(self._release_unsent, key=key)
            except InferenceError:
                pass
            raise

    @override
    async def generate(self, *, request: ModelRequest) -> ModelResponse:
        """Exact matches, including unavailable matches, never fall through to a provider."""
        key = Hashing.hash_json(
            value=RecordCodec.to_value(
                value=("model-response-v2", self.profile, RequestIdentity.fields(request))
            )
        ).value
        observer = (
            self.access.recorder if isinstance(self.access, WorkspaceInferenceAccess) else None
        )
        reference = None
        if observer is not None:
            reference = observer.journal(
                location=str(self.path.absolute()),
                profile=self.profile,
                fields=RecordCodec.to_value(value=RequestIdentity.fields(request)[:-1]),
                body=self._body(request) if self.access.requests else None,
            )
            key = reference.entry
        try:
            cached = await self._lookup(key=key, request=request)
        except TruncatedResponseError as error:
            if observer is not None:
                await observer.replayed(
                    entry=key,
                    payload=JournalReply.codec.dump_json(error.response),
                    outcome="truncated",
                )
            raise
        except InferenceTimeoutError:
            if observer is not None:
                await observer.replayed(entry=key, payload=None, outcome="timeout")
            raise
        if cached is not None:
            if observer is not None:
                await observer.replayed(entry=key, payload=JournalReply.codec.dump_json(cached))
            return cached
        if observer is not None and reference is not None:
            return await self._coordinated_miss(
                observer=observer, reference=reference, request=request
            )
        return await self._generate_new(key=key, request=request)

    async def _coordinated_miss(
        self, *, observer: RequestRecorder, reference: CaptureReference, request: ModelRequest
    ) -> ModelResponse:
        """Tie private rows to each workspace reservation, including nested retries."""

        async def reserve() -> None:
            """Create an owned placeholder only after the marker transaction closes."""
            await asyncio.to_thread(self._commit_capture, key=reference.entry, request=request)

        async def release() -> None:
            """Discard only an entry whose attempt was explicitly declined."""
            await asyncio.to_thread(self._release_unsent, key=reference.entry)

        with observer.defer_capture(reference=reference, write=reserve, release=release):
            return await self._generate_new(key=reference.entry, request=request)

    async def _generate_new(self, *, key: str, request: ModelRequest) -> ModelResponse:
        """Observe only a newly reserved provider call, including refused replies."""
        observer = (
            self.access.recorder if isinstance(self.access, WorkspaceInferenceAccess) else None
        )
        if self.gateway is None:
            raise ReplayUnavailableError(message="No exact response in the local replay journal.")
        try:
            response = await self._dispatch(request=request, gateway=self.gateway)
        except DispatchDeniedError:
            if observer is None:
                await asyncio.to_thread(self._release_unsent, key=key)
            raise
        except TruncatedResponseError as error:
            if observer is not None:
                await observer.failed(error=error)
            await self._record(key=key, response=error.response, request=request)
            raise
        except (InferenceTimeoutError, TimeoutError) as error:
            if observer is not None:
                await observer.failed(error=error)
            failure = (
                error
                if isinstance(error, InferenceTimeoutError)
                else InferenceTimeoutError(timeout_seconds=request.timeout_seconds)
            )
            if self.retain_responses and (observer is None or observer.attempt is not None):
                await asyncio.to_thread(
                    self._finish,
                    key=key,
                    response=_TimedOutResponse(
                        timeout_seconds=failure.timeout_seconds, setting=failure.setting
                    ),
                )
            raise failure from None
        if observer is not None:
            await observer.received(response=response)
        await self._record(key=key, response=response, request=request)
        return response

    async def _record(
        self, *, key: str, response: ModelResponse | TruncatedResponse, request: ModelRequest
    ) -> None:
        """Do not save an oversized body, even when retention was authorized."""
        observer = (
            self.access.recorder if isinstance(self.access, WorkspaceInferenceAccess) else None
        )
        if observer is not None and observer.attempt is None:
            # An inner journal served this request without a new dispatch.
            return
        if (
            request.discovery_output_bytes is not None
            and AttemptPolicy.returned_bytes(response) > request.discovery_output_bytes
        ):
            await asyncio.to_thread(self._refuse_body, key=key)
            return
        if observer is not None and isinstance(response, TruncatedResponse):
            # Preserve the locally replayable failure and usage, never the rejected fragment.
            response = replace(response, fragment=None)
        if observer is not None and self.retain_responses:
            await observer.captured(entry=key, payload=JournalReply.codec.dump_json(response))
        await asyncio.to_thread(self._finish, key=key, response=response)

    def _refuse_body(self, *, key: str) -> None:
        """Close the reservation using only a sanitized refusal marker."""
        with PrivateDatabase.private_database(path=self.path, create=True) as db:
            _ = db.execute(
                "UPDATE responses SET digest='oversize' WHERE key=? AND digest IS NULL", (key,)
            )

    async def _dispatch(self, *, request: ModelRequest, gateway: ModelGateway) -> ModelResponse:
        """Only explicit proof that nothing was released can justify an automatic retry."""
        self._require_delegate(gateway=gateway)
        for attempt in range(self.max_attempts):
            try:
                return await gateway.generate(request=request)
            except DispatchDeniedError as error:
                if not error.retryable or attempt + 1 == self.max_attempts:
                    raise
        raise AssertionError("A positive attempt limit is required")

    def _require_delegate(self, *, gateway: ModelGateway) -> None:
        """A standalone wrapper must also reject opaque delegates and policy changes."""
        if (
            type(gateway) is Gateway
            or type(gateway) is HostManagedGateway
            or type(gateway) is LiteLLMGateway
            or type(gateway) is ManagedInferenceGateway
            or type(gateway) is LocalReplayGateway
        ) and (gateway.access is self.access or self.access == InferenceAccess()):
            return
        raise DispatchDeniedError(
            message="Select a managed delegate or HostManagedGateway with matching access."
        )

    @staticmethod
    def read_response(*, digest: str, payload: bytes) -> ModelResponse:
        """Restore the retained response for the exact request."""
        return JournalReply.restore(entry=None, root=None, digest=digest, payload=payload)
