"""An attributable host statement about the earlier attempt."""

from __future__ import annotations

from enum import StrEnum


class RecoveryDisposition(StrEnum):
    """An attributable host statement about the earlier attempt."""

    REFUSE = "refuse"
    VERIFIED_NO_EFFECT = "verified_no_effect"
    VERIFIED_RESPONSE = "verified_response"
    ACCEPT_DUPLICATE_RISK = "accept_duplicate_risk"
