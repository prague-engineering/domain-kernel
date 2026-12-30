"""Verify captured replies using the contract of the original journal entry."""

from __future__ import annotations

import hmac
from typing import TYPE_CHECKING, final

from pydantic import TypeAdapter, ValidationError

from domain_kernel.discovery.application.errors.inference_timeout_error import InferenceTimeoutError
from domain_kernel.discovery.application.errors.replay_unavailable_error import (
    ReplayUnavailableError,
)
from domain_kernel.discovery.application.errors.truncated_response_error import (
    TruncatedResponseError,
)
from domain_kernel.discovery.application.policies.attempt_policy import AttemptPolicy
from domain_kernel.discovery.application.results.model_response import ModelResponse
from domain_kernel.discovery.application.results.truncated_response import TruncatedResponse
from domain_kernel.discovery.infrastructure.replay.receipt_keys import ReceiptKeys
from domain_kernel.discovery.infrastructure.replay.timed_out_response import _TimedOutResponse
from domain_kernel.shared.errors.stale_state_error import StaleStateError
from domain_kernel.shared.hashing import Hashing

if TYPE_CHECKING:
    from pathlib import Path

    from domain_kernel.discovery.application.value_objects.execution_key import ExecutionKey


@final
class JournalReply:
    """Bind new responses to their specific entry while preserving historical v2 checks."""

    codec = TypeAdapter(ModelResponse | TruncatedResponse | _TimedOutResponse)

    @staticmethod
    def digest(*, key: ExecutionKey, entry: str, payload: bytes) -> str:
        """A valid body from a different request cannot authorize this one."""
        return JournalReply.binding(
            key=key, entry=entry, response=key.body("journal-response", payload)
        )

    @staticmethod
    def binding(*, key: ExecutionKey, entry: str, response: str) -> str:
        """Compare a saved receipt without reading the body back into memory."""
        return key.fingerprint("response-entry", (entry, response))

    @classmethod
    def checked(
        cls, *, payload: bytes, coordinated: bool
    ) -> ModelResponse | TruncatedResponse | _TimedOutResponse:
        """Keep restricted identifiers out of coordinated replay, including old captures."""
        try:
            stored = cls.codec.validate_json(payload)
        except ValidationError:
            raise ReplayUnavailableError(
                message="Restore an intact, compatible response journal."
            ) from None
        if (
            coordinated
            and not isinstance(stored, _TimedOutResponse)
            and AttemptPolicy.restricted_metadata(stored)
        ):
            raise ReplayUnavailableError(message="The response contains restricted metadata.")
        return stored

    @classmethod
    def restore(
        cls, *, entry: str | None, root: Path | None, digest: str, payload: bytes
    ) -> ModelResponse:
        """Check the selected version before parsing a response or surfacing its outcome."""
        coordinated = entry is not None and entry.startswith("hmac-sha256:")
        if coordinated and entry is not None:
            try:
                key = ReceiptKeys.load(root=root, create=False)
            except StaleStateError:
                raise ReplayUnavailableError(
                    message="Restore the original discovery receipt key."
                ) from None
            expected = cls.digest(key=key, entry=entry, payload=payload)
        else:
            expected = Hashing.hash_bytes(content=payload).value
        if not hmac.compare_digest(expected.encode(), digest.encode()):
            raise ReplayUnavailableError(message="The local response failed its integrity check.")

        stored = cls.checked(payload=payload, coordinated=coordinated)
        if isinstance(stored, TruncatedResponse):
            raise TruncatedResponseError(response=stored)
        if isinstance(stored, _TimedOutResponse):
            raise InferenceTimeoutError(
                timeout_seconds=stored.timeout_seconds, setting=stored.setting
            )
        return stored
