"""Read authorized capture evidence without invoking a gateway or repairing storage."""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal

from pydantic import TypeAdapter

from domain_kernel.data_handling import DataAction, DataCategory
from domain_kernel.discovery.application.errors.replay_unavailable_error import (
    ReplayUnavailableError,
)
from domain_kernel.discovery.application.results.model_response import ModelResponse
from domain_kernel.discovery.domain.value_objects.replay_availability import ReplayAvailability
from domain_kernel.discovery.infrastructure.replay.journal_reply import JournalReply
from domain_kernel.discovery.infrastructure.replay.private_database import PrivateDatabase

if TYPE_CHECKING:
    from domain_kernel._journal_payloads import Journal
    from domain_kernel.discovery.application.value_objects.execution_key import ExecutionKey
    from domain_kernel.discovery.domain.value_objects.capture_reference import CaptureReference


type _Status = Literal["available", "omitted", "restricted", "removed", "unknown"]


def _best(first: _Status, second: _Status) -> _Status:
    """Prefer a verified body, then preserve any unresolved access or integrity limit."""
    priority = ("omitted", "removed", "unknown", "restricted", "available")
    return first if priority.index(first) >= priority.index(second) else second


def _check(
    *, journal: Journal | None, key: ExecutionKey, capture: CaptureReference, category: DataCategory
) -> _Status:
    """Read only the selected column, and only under a current independent grant."""
    reply = category is DataCategory.MODEL_RESPONSE
    expected = capture.response if reply else capture.request
    if expected is None:
        return "omitted"
    if (
        journal is None
        or (reply and not journal.readable)
        or not journal.access.allows(
            action=DataAction.READ, category=category, reference=capture.entry
        )
    ):
        return "restricted"
    try:
        if not journal.path.exists():
            return "removed"
        with PrivateDatabase.private_database(path=journal.path, create=False) as db:
            row = TypeAdapter(tuple[bytes | None, str | None] | None).validate_python(
                db.execute(
                    "SELECT payload,digest FROM responses WHERE key=?"
                    if reply
                    else "SELECT request,NULL FROM captures WHERE key=?",
                    (capture.entry,),
                ).fetchone(),
                strict=True,
            )
    except ReplayUnavailableError:
        return "unknown"
    if row is None or row[0] is None:
        return "removed"
    payload = row[0]
    return (
        _reply_status(
            key=key, entry=capture.entry, payload=payload, digest=row[1], expected=expected
        )
        if reply
        else "available"
        if key.body("journal-request", payload) == expected
        else "unknown"
    )


def _reply_status(
    *, key: ExecutionKey, entry: str, payload: bytes, digest: str | None, expected: str
) -> _Status:
    """Require the same integrity and metadata checks as an actual response read."""
    if (
        JournalReply.digest(key=key, entry=entry, payload=payload) != digest
        or key.body("journal-response", payload) != expected
    ):
        return "unknown"
    try:
        stored = JournalReply.checked(payload=payload, coordinated=True)
    except ReplayUnavailableError:
        return "unknown"
    return "available" if isinstance(stored, ModelResponse) else "omitted"


def availability(
    *, stores: tuple[Journal, ...], key: ExecutionKey, captures: tuple[CaptureReference, ...]
) -> dict[str, ReplayAvailability]:
    """Combine independent body observations only within the same committed attempt."""
    bindings = {key.fingerprint("journal", str(j.path.absolute())): j for j in stores}
    result: dict[str, ReplayAvailability] = {}
    for capture in captures:
        journal = bindings.get(capture.journal)
        observed = ReplayAvailability(
            request=_check(
                journal=journal, key=key, capture=capture, category=DataCategory.MODEL_REQUEST
            ),
            response=_check(
                journal=journal, key=key, capture=capture, category=DataCategory.MODEL_RESPONSE
            ),
        )
        prior = result.get(capture.attempt_id)
        result[capture.attempt_id] = (
            observed
            if prior is None
            else ReplayAvailability(
                request=_best(prior.request, observed.request),
                response=_best(prior.response, observed.response),
            )
        )
    return result
