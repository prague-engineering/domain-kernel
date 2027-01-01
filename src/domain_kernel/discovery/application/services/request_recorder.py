"""One model stage call, from the final adapter to validation or interruption."""

from __future__ import annotations

import asyncio
import json
import logging
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from time import monotonic
from typing import TYPE_CHECKING, Literal

from domain_kernel.discovery.application.errors.dispatch_denied_error import DispatchDeniedError
from domain_kernel.discovery.application.errors.dispatch_uncertain_error import (
    DispatchUncertainError,
)
from domain_kernel.discovery.application.errors.inference_timeout_error import InferenceTimeoutError
from domain_kernel.discovery.application.errors.replay_unavailable_error import (
    ReplayUnavailableError,
)
from domain_kernel.discovery.application.errors.truncated_response_error import (
    TruncatedResponseError,
)
from domain_kernel.discovery.application.policies.attempt_policy import AttemptPolicy
from domain_kernel.discovery.application.policies.dispatch_policy import DispatchPolicy
from domain_kernel.discovery.application.policies.logical_request_policy import LogicalRequestPolicy
from domain_kernel.discovery.domain.enums.recovery_disposition import RecoveryDisposition
from domain_kernel.discovery.domain.value_objects.capture_reference import CaptureReference
from domain_kernel.discovery.domain.value_objects.dispatch_attempt import DispatchAttempt
from domain_kernel.discovery.domain.value_objects.journal_read import JournalRead
from domain_kernel.discovery.domain.value_objects.provider_report import ProviderReport
from domain_kernel.discovery.domain.value_objects.replay_availability import ReplayAvailability
from domain_kernel.shared.application.idempotency.dispatch_identity import dispatch_identity
from domain_kernel.shared.application.idempotency.idempotency_conflict_error import (
    IdempotencyConflictError,
)
from domain_kernel.shared.domain.codecs.record_codec import RecordCodec
from domain_kernel.shared.errors.missing_capability_error import MissingCapabilityError
from domain_kernel.shared.errors.stale_state_error import StaleStateError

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
    handed: bool = False
    _timing: tuple[float | None, str | None] | None = None
    _late: bool = False
    _stage_key: str = ""
    _request_bytes: int = 0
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

    async def begin(self, *, request: ModelRequest) -> None:
        """Bind stage preparation to the same clock across retries and restarts."""
        name = DispatchPolicy.stage_name(self._identity(request=request, content=None))
        self._stage_key = f"{self.writer.current.key}/{name}"
        await self.writer.begin_stage(name=name)

    async def verified(self, *, request: ModelRequest) -> ModelResponse | None:
        """Replay a host-verified result only against its original semantic request."""
        frame = self._identity(request=request, content=None)
        for saved in self.writer.current.header.requests:
            if (
                not saved.attempts
                or replace(
                    saved,
                    id=frame.id,
                    assembled=None,
                    attempts=(),
                    reservation_ids=(),
                    journal_reads=(),
                )
                != frame
            ):
                continue
            attempt = saved.attempts[-1]
            choice = self.writer.ledger.decision(previous=attempt.id)
            if choice is None or choice.disposition is not RecoveryDisposition.VERIFIED_RESPONSE:
                continue
            supplied = self.writer.owner.verified_response
            if (
                supplied is None
                or choice.response_digest != supplied.digest
                or replace(choice.plan, version=self.writer.owner.run.snapshot.version)
                != DispatchPolicy.plan(run=self.writer.owner.run, request=saved)
            ):
                raise ReplayUnavailableError(
                    message="Supply the previously verified reply for this request."
                )
            self.writer.guidance.require_processing(attempt.id)
            supplied.verify(plan=choice.plan, ceiling=attempt.ceiling_bytes)
            self._request_id = saved.id
            self._read = JournalRead(
                attempt_id=attempt.id, read_at=datetime.now(UTC), outcome="received"
            )
            updated = replace(
                saved,
                journal_reads=(*saved.journal_reads, self._read),
                attempts=(*saved.attempts[:-1], replace(attempt, slot_active=False)),
            )
            await self.writer.save(record=self._record(updated), verified=choice)
            return supplied.response
        return None

    def marker(self, *, default: Invocation) -> Invocation:
        """Replace random allocation only for a valid previously planned repeat."""
        grant = DispatchPolicy.grant(ledger=self.writer.ledger, request=self.logical)
        if grant is None:
            return default
        return DispatchPolicy.planned(run=self.writer.owner.run, request=self.logical)

    def timeout(self) -> tuple[float | None, str | None]:
        """Resolve the live time bound without extending the last observed remainder."""
        return DispatchPolicy.timeout(
            ledger=self.writer.owner.clock.observe(self.writer.ledger), stage=self._stage_key
        )

    async def _require_strategy(self, *, process: Callable[[], None] | None = None) -> None:
        """Reject a changed gateway before any reserved request can leave the SDK."""
        try:
            current = self.writer.current_profile()
        except (MissingCapabilityError, ValueError, TypeError, OSError):
            raise DispatchDeniedError(
                message="Restore the structured discovery capability."
            ) from None
        if current != self.writer.profile:
            raise DispatchDeniedError(message="Restore the original discovery execution policy.")
        if process is not None:
            process()
        task = asyncio.current_task()
        if task is not None and task.cancelling():
            # Deliver a host-requested cancellation before settlement awaits the database.
            await asyncio.sleep(0)
            raise asyncio.CancelledError

    async def handoff(self, *, request: ModelRequest) -> ModelRequest:
        """Check the committed marker, both current leases, stop signal and clocks."""
        self.handed = False
        attempt = self.attempt
        if attempt is None:
            raise IdempotencyConflictError
        await self.writer.check_entry()
        await self._require_strategy()
        self._timing = self.timeout()
        self._started = monotonic()
        authorized = any(
            item.consumed and item.plan.planned_attempt_id == attempt.id
            for item in self.writer.ledger.decisions
        )
        return replace(
            request,
            timeout_seconds=self._timing[0],
            request_id=attempt.id if authorized else request.request_id,
        )

    async def release(
        self, *, authorize: Callable[[], None], process: Callable[[], None]
    ) -> float | None:
        """Bracket the asynchronous fence with current permission for the exact handoff."""
        authorize()
        await self.writer.check_entry()
        _ = self.timeout()
        authorize()
        await self._require_strategy()
        await self.writer.check_entry()
        authorize()
        await self._require_strategy(process=process)
        # The host holds the grant through entry. It does not hold the gateway policy.
        await self._require_strategy()
        self.writer.require_unexpired()
        timing = self.timeout()
        if self._started is None or self._timing is None:
            raise IdempotencyConflictError
        original, setting = self._timing
        if original is not None and monotonic() - self._started >= original:
            raise DispatchDeniedError(
                message=f"{setting} expired before dispatch. Start new authorized work."
            )
        self._timing = timing
        self.handed = True
        return timing[0]

    def measure(self, *, request: ModelRequest, content: bytes | None) -> int:
        """Measure wire bytes or the complete canonical structured adapter input."""
        limits = DispatchPolicy.limits(self.writer.ledger)
        if request.max_output_tokens is None or request.max_output_tokens > (
            limits["discovery.max_output_tokens"].effective or 0
        ):
            raise DispatchDeniedError(
                message="Request a finite output token count within the configured maximum."
            )
        if content is None:
            fields = {
                "instructions": request.instructions,
                "schema": request.response_schema_json,
                "context": request.context_json,
                "inputs": RecordCodec.to_value(
                    value=tuple((p.text, p.evidence, p.is_table) for p in request.inputs)
                ),
                "stage": request.provider_stage,
                "profile": self.profile,
                "output_tokens": request.max_output_tokens,
                "provider_limit": request.use_provider_output_limit,
                "continuation": request.discovery_continuation,
                "pending": request.discovery_pending_concepts,
                "pins": request.approved_concept_pins,
                "aliases": request.approved_concept_aliases,
            }
            content = json.dumps(
                fields, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False
            ).encode()
        if len(content) > (limits["discovery.max_request_bytes"].effective or 0):
            raise DispatchDeniedError(
                message="The complete request exceeds the configured input budget. Reduce its size."
            )
        return len(content)

    def correlated(self, *, request: ModelRequest) -> ModelRequest:
        """Expose a protected SDK frame correlation without an unkeyed input digest."""
        logical = self._identity(request=request, content=None)
        return replace(request, request_id=f"{logical.run_id.value}/{logical.id}")

    async def prepare(self, *, request: ModelRequest, content: bytes | None) -> None:
        """Commit a prepared operation independently of its first reservation."""
        if not self._stage_key:
            await self.begin(request=request)
        self._request_bytes = self.measure(request=request, content=content)
        prepared = self._identity(request=request, content=content)
        logical = LogicalRequestPolicy.bind(
            owner=self.writer.current.header, prepared=prepared, expected_id=self._request_id
        )
        if logical is prepared:
            await self.writer.save(record=self._record(logical))
        self._request_id = logical.id
        self._attempt_id = None
        self._timing = None
        self.handed = False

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
        timeout, setting = self.timeout()
        grant = DispatchPolicy.grant(ledger=self.writer.ledger, request=logical)
        if grant is not None and client_request_id is not None:
            client_request_id = grant.plan.planned_attempt_id
        attempt = DispatchAttempt(
            request_bytes=self._request_bytes,
            request_measurement="structured_json" if content is None else "encoded_body",
            requested_tokens=request.max_output_tokens,
            timeout_seconds=timeout,
            controlling_timeout=setting,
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
                attempts=(
                    *(
                        replace(item, slot_active=False) if item.slot_active else item
                        for item in logical.attempts
                    ),
                    attempt,
                ),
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
        settled = replace(attempt, uncertain=False, slot_active=False)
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
            if self._timing:
                attempt = replace(
                    attempt, timeout_seconds=self._timing[0], controlling_timeout=self._timing[1]
                )
            attempt = replace(
                attempt,
                ended_at=datetime.now(UTC),
                elapsed_seconds=monotonic() - self._started,
                slot_active=attempt.slot_active and attempt.transport is not None,
                cleanup="host_owned" if attempt.transport is None else "released",
                handoff="not_sent"
                if attempt.outcome == "denied"
                else "observed"
                if self.handed
                else "unknown",
            )
        if attempt != previous:
            logical = self.logical
            try:
                await self.writer.save(
                    record=self._record(
                        replace(logical, attempts=(*logical.attempts[:-1], attempt))
                    )
                )
            except StaleStateError:
                if not self._late:
                    self._late = True
                    logging.getLogger(__name__).info(
                        "Discarded late %s for attempt %s under generation %s.",
                        attempt.outcome,
                        attempt.id,
                        attempt.lease_generation,
                    )
                raise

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
        stopped = replace(AttemptPolicy.failure(attempt=attempt, error=error), slot_active=False)
        if isinstance(error, InferenceTimeoutError):
            stopped = replace(stopped, diagnostic=str(error))
        elif isinstance(error, DispatchDeniedError):
            stopped = replace(stopped, diagnostic=str(error)[:256])
        elif stopped.outcome == "timeout" and not stopped.diagnostic:
            stopped = replace(stopped, diagnostic=str(InferenceTimeoutError(timeout_seconds=None)))
        elif stopped.outcome in ("truncated", "invalid") and not stopped.diagnostic:
            stopped = replace(
                stopped,
                diagnostic=f"Rejected response. Check the {stopped.ceiling_bytes} byte limit.",
            )
        await self.observe(stopped, finish=True)
        if stopped.outcome == "denied" and attempt.outcome != "denied":
            # A delegate can retry a proven refusal before any enclosing journal returns.
            # Close all its unused entries while the workspace still fences this attempt.
            for _, release in self._journals.values():
                await release()

    async def validated(self, *, valid: bool) -> None:
        """A reply becomes successful only after the actual stage validator accepts it."""
        attempt = self.attempt
        if (read := self._read) is not None:
            request = self.logical
            original = next((item for item in request.attempts if item.id == read.attempt_id), None)
            if original is None or request.journal_reads[-1:] != (read,):
                raise IdempotencyConflictError
            latest = replace(
                read,
                outcome="success" if valid else "invalid",
                diagnostic=None if valid else AttemptPolicy.invalid_diagnostic(original),
            )
            updated = replace(request, journal_reads=(*request.journal_reads[:-1], latest))
            await self.writer.save(record=self._record(updated))
            self._read = latest
        elif attempt is not None and attempt.outcome == "received":
            await self.observe(
                replace(attempt, outcome="success") if valid else AttemptPolicy.invalid(attempt)
            )

    def rejected_captures(self) -> tuple[CaptureReference, ...]:
        """An interrupted reply can fail validation on first use after a restart."""
        attempt = self.attempt
        if self._read is not None and self._read.outcome == "received":
            identifier = self._read.attempt_id
        elif attempt is not None and attempt.outcome == "received":
            identifier = attempt.id
        else:
            return ()
        return tuple(
            ref
            for ref in self.writer.current.captures
            if ref.attempt_id == identifier and ref.response is not None
        )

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
        repeats = tuple(
            d.plan.planned_attempt_id
            for d in self.writer.ledger.decisions
            if d.disposition.value in ("accept_duplicate_risk", "verified_no_effect")
            and any(
                ref.identity == identity and ref.attempt_id == d.plan.previous_attempt_id
                for ref in record.captures
            )
        )
        entry = key.fingerprint(
            "model-response-v3", (identity, invalid, repeats) if repeats else (identity, invalid)
        )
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
