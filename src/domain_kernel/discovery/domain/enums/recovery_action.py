"""The first safe action for one unresolved step. Reading it grants no authority."""

from __future__ import annotations

from enum import StrEnum


class RecoveryAction(StrEnum):
    """The first safe action for one unresolved step. Reading it grants no authority."""

    STOP_RUN = "stop_run"
    RESUME_ADMITTED = "resume_admitted"
    USE_SAVED_REPLY = "use_saved_reply"
    CHECK_PREVIOUS_ATTEMPT = "check_previous_attempt"
    RETRY_WITHIN_POLICY = "retry_within_policy"
