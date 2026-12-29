"""Read authorized capture evidence without invoking a gateway or repairing storage."""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal

from pydantic import TypeAdapter

from domain_kernel.data_handling import DataAction, DataCategory
from domain_kernel.discovery.application.errors.replay_unavailable_error import (
    ReplayUnavailableError,
)
from domain_kernel.discovery.domain.value_objects.replay_availability import ReplayAvailability
from domain_kernel.discovery.infrastructure.replay.journal_reply import JournalReply
from domain_kernel.discovery.infrastructure.replay.private_database import PrivateDatabase

if TYPE_CHECKING:
    from domain_kernel._journal_payloads import Journal
    from domain_kernel.discovery.application.value_objects.execution_key import ExecutionKey
    from domain_kernel.discovery.domain.value_objects.capture_reference import CaptureReference


def _check(
    *, journal: Journal, key: ExecutionKey, capture: CaptureReference, category: DataCategory
) -> Literal["available", "omitted", "restricted", "removed", "unknown"]:
    """Read only the selected column, and only under a current independent grant."""
    reply = category is DataCategory.MODEL_RESPONSE
    expected = capture.response if reply else capture.request
    if expected is None:
        return "omitted"
    if (reply and not journal.readable) or not journal.access.allows(
        action=DataAction.READ, category=category, reference=capture.entry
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
    intact = (
        not reply or JournalReply.digest(key=key, entry=capture.entry, payload=row[0]) == row[1]
    )
    observed = key.body("journal-response" if reply else "journal-request", row[0])
    return "available" if intact and observed == expected else "unknown"


def availability(
    *, stores: tuple[Journal, ...], key: ExecutionKey, captures: tuple[CaptureReference, ...]
) -> dict[str, ReplayAvailability]:
    """Only configured paths can contribute exact, matching body pairs."""
    bindings = {key.fingerprint("journal", str(j.path.absolute())): j for j in stores}
    result: dict[str, ReplayAvailability] = {}
    for capture in captures:
        journal = bindings.get(capture.journal)
        if journal is None:
            continue
        observed = ReplayAvailability(
            request=_check(
                journal=journal, key=key, capture=capture, category=DataCategory.MODEL_REQUEST
            ),
            response=_check(
                journal=journal, key=key, capture=capture, category=DataCategory.MODEL_RESPONSE
            ),
        )
        prior = result.get(capture.attempt_id)
        if prior is None or observed.available:
            result[capture.attempt_id] = observed
    return result
