"""One model stage call, from the final adapter to validation or interruption."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from time import monotonic
from typing import TYPE_CHECKING, Literal

from domain_kernel.discovery.application.errors.dispatch_uncertain_error import (
    DispatchUncertainError,
)
from domain_kernel.discovery.application.errors.truncated_response_error import (
    TruncatedResponseError,
)
from domain_kernel.discovery.application.policies.attempt_policy import AttemptPolicy
from domain_kernel.discovery.application.policies.logical_request_policy import LogicalRequestPolicy
from domain_kernel.discovery.domain.value_objects.capture_reference import CaptureReference
from domain_kernel.discovery.domain.value_objects.dispatch_attempt import DispatchAttempt
from domain_kernel.discovery.domain.value_objects.journal_read import JournalRead
from domain_kernel.discovery.domain.value_objects.provider_report import ProviderReport
from domain_kernel.discovery.domain.value_objects.replay_availability import ReplayAvailability
from domain_kernel.shared.application.idempotency.dispatch_identity import dispatch_identity
from domain_kernel.shared.application.idempotency.idempotency_conflict_error import (
    IdempotencyConflictError,
)

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Generator

    from domain_kernel.discovery.application.requests.model_request import ModelRequest
    from domain_kernel.discovery.application.results.model_response import ModelResponse
    from domain_kernel.discovery.application.services.execution_writer import ExecutionWriter
    from domain_kernel.discovery.domain.value_objects.invocation_record import InvocationRecord
    from domain_kernel.discovery.domain.value_objects.logical_request import LogicalRequest
    from domain_kernel.shared.application.idempotency.invocation import Invocation
    from domain_kernel.shared.json_value import JsonValue

    type _JournalAction = Callable[[], Awaitable[None]]


@dataclass(slots=True, kw_only=True)
class RequestRecorder:
    """Bind the final model input to the live reader without exposing writer capabilities to it."""

    writer: ExecutionWriter
    profile: JsonValue = field(repr=False)
    stage_pass: str
    recovered_attempts: frozenset[str] | None
    fresh: bool
    _request_id: str | None = None
    _attempt_id: str | None = None
    _read: JournalRead | None = None
    _started: float | None = None
    _journals: dict[CaptureReference, tuple[_JournalAction, _JournalAction]] = field(
        default_factory=dict, init=False, repr=False
    )

    @contextmanager
    def defer_capture(
        self, *, reference: CaptureReference, write: _JournalAction, release: _JournalAction
    ) -> Generator[None]:
        """Bind each live journal miss to the reservations made inside its delegate."""
        if reference in self._journals:
            raise IdempotencyConflictError
        self._journals[reference] = (write, release)
        try:
            yield
        finally:
            del self._journals[reference]

    @property
    def logical(self) -> LogicalRequest:
        """Resolve the current logical header from the last confirmed checkpoint."""
        for req in self.writer.current.header.requests:
            if req.id == self._request_id:
                return req
        raise IdempotencyConflictError

    @property
    def attempt(self) -> DispatchAttempt | None:
        """A cache hit or refusal before reservation is not a new attempt."""
        if self._attempt_id is None:
            return None
        saved = self.logical.attempts[-1]
        if saved.id != self._attempt_id:
            raise IdempotencyConflictError
        return saved

    def _record(self, logical: LogicalRequest) -> InvocationRecord:
        """Keep stable request order and every older outcome when appending one fact."""
        return self.writer.current.with_request(request=logical)

    def _identity(self, *, request: ModelRequest, content: bytes | None) -> LogicalRequest:
        """Calculate the stage commitment before and after the selected adapter mapping."""
        if request.scope != self.writer.owner.run.snapshot.scope:
            raise IdempotencyConflictError
        return LogicalRequestPolicy.identify(
            key=self.writer.key,
            owner=self.writer.current.header,
            request=request,
            profile=self.profile,
            stage_pass=self.stage_pass,
            policy=self.writer.profile.identity,
            content=content,
        )

    def correlated(self, *, request: ModelRequest) -> ModelRequest:
        """Expose a protected SDK frame correlation without an unkeyed input digest."""
        logical = self._identity(request=request, content=None)
        return replace(request, request_id=f"{logical.run_id.value}/{logical.id}")

    async def prepare(self, *, request: ModelRequest, content: bytes | None) -> None:
        """Commit a prepared operation independently of its first reservation."""
        prepared = self._identity(request=request, content=content)
        logical = LogicalRequestPolicy.bind(
            owner=self.writer.current.header, prepared=prepared, expected_id=self._request_id
        )
        if logical is prepared:
            await self.writer.save(record=self._record(logical))
        self._request_id = logical.id
        self._attempt_id = None

    def _trigger(
        self, logical: LogicalRequest
    ) -> Literal["initial", "retry", "review", "repair", "resumption", "fresh"]:
        """Separate an identical resend from a changed review, repair or takeover."""
        if logical.attempts:
            if self.recovered_attempts and logical.attempts[-1].id in self.recovered_attempts:
                return "resumption"
            return "retry"
        match logical.stage_pass:
            case "targeted":
                return "repair"
            case "whole-graph":
                return "review"
            case _:
                pass
        if self.recovered_attempts is not None:
            return "resumption"
        return "fresh" if self.fresh else "initial"

    async def reserve(
        self,
        *,
        request: ModelRequest,
        pending: Invocation,
        content: bytes | None,
        client_request_id: str | None,
    ) -> None:
        """Commit one possible attempt together with workspace dispatch exclusion."""
        if self._request_id is None:
            raise IdempotencyConflictError
        logical = LogicalRequestPolicy.bind(
            owner=self.writer.current.header,
            prepared=self._identity(request=request, content=content),
            expected_id=self._request_id,
        )
        if (
            pending.idempotency_key != logical.id
            or pending.project_id != self.writer.owner.run.snapshot.scope.project_id
            or pending.model_id != self.writer.owner.run.snapshot.scope.model_id
            or request.discovery_output_bytes is None
        ):
            raise IdempotencyConflictError
        messages, schema = LogicalRequestPolicy.mapped(
            key=self.writer.key, logical=logical, content=content
        )
        self._started = monotonic()
        attempt = DispatchAttempt(
            id=dispatch_identity(request_key=logical.id, marker=pending.request_hash.value),
            run_id=logical.run_id,
            invocation_id=logical.invocation_id,
            request_id=logical.id,
            ordinal=len(logical.attempts) + 1,
            predecessor_id=logical.attempts[-1].id if logical.attempts else None,
            lease_generation=self.writer.generation,
            trigger=self._trigger(logical),
            provider_profile=logical.provider_profile,
            client_request_id=client_request_id,
            transport=None if content is None else self.writer.key.body("transport", content),
            assembled_instructions=messages,
            assembled_schema=schema,
            started_at=datetime.now(UTC),
            ceiling_bytes=request.discovery_output_bytes,
            report=ProviderReport(),
            replay=ReplayAvailability(request="omitted", response="omitted"),
        )
        record = self._record(
            replace(
                logical,
                reservation_ids=(*logical.reservation_ids, attempt.id),
                attempts=(*logical.attempts, attempt),
            )
        )
        captures = tuple(replace(item, attempt_id=attempt.id) for item in self._journals)
        try:
            await self.writer.save(
                record=replace(record, captures=record.captures + captures), pending=pending
            )
        finally:
            # On a lost acknowledgement the writer re-reads the checkpoint. Preserve
            # an authorized capture only if this exact new reservation was observed.
            if self.logical.reservation_ids[-1:] == (attempt.id,):
                for write, _ in self._journals.values():
                    await write()
        self._attempt_id = attempt.id

    async def resolve(self, *, pending: Invocation) -> None:
        """Settle only the measured attempt belonging to this exact workspace claim."""
        attempt = self.attempt
        logical = self.logical
        scope = self.writer.owner.run.snapshot.scope
        if (
            attempt is None
            or not attempt.uncertain
            or attempt.ended_at is None
            or pending.operation != "pending_model_dispatch"
            or pending.project_id != scope.project_id
            or pending.model_id != scope.model_id
            or pending.idempotency_key != logical.id
            or attempt.id
            != dispatch_identity(request_key=logical.id, marker=pending.request_hash.value)
        ):
            raise IdempotencyConflictError
        settled = replace(attempt, uncertain=False)
        record = self._record(replace(logical, attempts=(*logical.attempts[:-1], settled)))
        try:
            await self.writer.save(record=record, resolving=pending)
        except DispatchUncertainError:
            # A failed settlement is not a stage rejection. Leave the reconciled receipt intact.
            self._attempt_id = None
            raise

    async def observe(self, attempt: DispatchAttempt, *, finish: bool = False) -> None:
        """Save facts only on the current reservation and stop its local clock once."""
        previous = self.attempt
        if (
            previous is None
            or self._started is None
            or attempt.id != previous.id
            or attempt.uncertain != previous.uncertain
        ):
            raise IdempotencyConflictError
        if finish and previous.ended_at is None:
            attempt = replace(
                attempt, ended_at=datetime.now(UTC), elapsed_seconds=monotonic() - self._started
            )
        if attempt != previous:
            logical = self.logical
            await self.writer.save(
                record=self._record(replace(logical, attempts=(*logical.attempts[:-1], attempt)))
            )

    async def received(self, *, response: ModelResponse) -> None:
        """Stop the SDK interval before downstream decoding and validation."""
        attempt = self.attempt
        if attempt is not None and attempt.ended_at is None:
            await self.observe(
                AttemptPolicy.received(
                    attempt=attempt,
                    key=self.writer.key,
                    response=response,
                ),
                finish=True,
            )

    async def failed(self, *, error: BaseException) -> None:
        """Classify a stopped call, preserving measured fragments and reports."""
        attempt = self.attempt
        if attempt is None:
            return
        if isinstance(error, TruncatedResponseError) and attempt.ended_at is None:
            attempt = AttemptPolicy.received(
                attempt=attempt, key=self.writer.key, response=error.response
            )
        stopped = AttemptPolicy.failure(attempt=attempt, error=error)
        await self.observe(stopped, finish=True)
        if stopped.outcome == "denied" and attempt.outcome != "denied":
            # A delegate can retry a proven refusal before any enclosing journal returns.
            # Close all its unused entries while the workspace still fences this attempt.
            for _, release in self._journals.values():
                await release()

    async def validated(self, *, valid: bool) -> None:
        """A reply becomes successful only after the actual stage validator accepts it."""
        attempt = self.attempt
        if self._read is not None:
            request = self.logical
            if request.journal_reads[-1] != self._read:
                raise IdempotencyConflictError
            latest = replace(self._read, outcome="success" if valid else "invalid")
            updated = replace(request, journal_reads=(*request.journal_reads[:-1], latest))
            await self.writer.save(record=self._record(updated))
            self._read = latest
        elif attempt is not None and attempt.outcome == "received":
            await self.observe(replace(attempt, outcome="success" if valid else "invalid"))

    def journal(
        self, *, location: str, profile: str, fields: JsonValue, body: bytes | None
    ) -> CaptureReference:
        """Namespace new journal reads without reinterpreting a version-two entry."""
        key = self.writer.key
        record = self.writer.current
        journal = key.fingerprint("journal", location)
        identity = key.fingerprint(
            "entry",
            (
                record.header.id.value,
                record.header.issuance,
                record.header.policy,
                self.stage_pass,
                self.profile,
                profile,
                fields,
            ),
        )
        # A recovered body can fail validation for the first time on a journal read.
        # Move past that entry once, without rewriting the interrupted send.
        rejected = {
            send.id
            for req in record.header.requests
            for send in req.attempts
            if send.outcome == "invalid"
        }
        rejected.update(
            read.attempt_id
            for req in record.header.requests
            for read in req.journal_reads
            if read.outcome == "invalid"
        )
        invalid = sum(
            1
            for item in record.captures
            if item.journal == journal and item.identity == identity and item.attempt_id in rejected
        )
        entry = key.fingerprint("model-response-v3", (identity, invalid))
        return CaptureReference(
            journal=journal,
            entry=entry,
            identity=identity,
            attempt_id="",
            request=None if body is None else key.body("journal-request", body),
        )

    async def captured(self, *, entry: str, payload: bytes) -> None:
        """Commit a protected expected reply before the independently governed local write."""
        attempt = self.attempt
        if attempt is None:
            return
        record = self.writer.current
        digest = self.writer.key.body("journal-response", payload)
        captures = tuple(
            replace(item, response=digest)
            if item.attempt_id == attempt.id and item.entry == entry
            else item
            for item in record.captures
        )
        await self.writer.save(record=replace(record, captures=captures))

    async def replayed(
        self,
        *,
        entry: str,
        payload: bytes | None,
        outcome: Literal["received", "truncated", "timeout"] = "received",
    ) -> None:
        """Attribute an authorized cache read to its original committed delivery."""
        record = self.writer.current
        reference = next((item for item in reversed(record.captures) if item.entry == entry), None)
        expected = None if payload is None else self.writer.key.body("journal-response", payload)
        if (
            reference is None
            or reference.response != expected
            or (payload is None) != (outcome == "timeout")
        ):
            raise IdempotencyConflictError
        for request in record.header.requests:
            if any(
                item.id == reference.attempt_id
                and (outcome != "timeout" or item.outcome == "timeout")
                for item in request.attempts
            ):
                self._request_id = request.id
                self._read = JournalRead(
                    attempt_id=reference.attempt_id, read_at=datetime.now(UTC), outcome=outcome
                )
                reads = (*request.journal_reads, self._read)
                await self.writer.save(record=self._record(replace(request, journal_reads=reads)))
                return
        raise IdempotencyConflictError
