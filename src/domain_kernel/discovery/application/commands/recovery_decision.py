"""Choose one disposition. The acting client supplies the authenticated host identity."""

from __future__ import annotations

from dataclasses import dataclass

from domain_kernel.discovery.application.commands.verified_response import VerifiedResponse
from domain_kernel.discovery.domain.enums.recovery_disposition import RecoveryDisposition


@dataclass(frozen=True, slots=True, kw_only=True)
class RecoveryDecision:
    """Choose one disposition. The acting client supplies the authenticated host identity."""

    disposition: RecoveryDisposition
    verified_response: VerifiedResponse | None = None

    def __post_init__(self) -> None:
        """Only verified recovery accepts a response."""
        if (
            type(self.disposition) is not RecoveryDisposition
            or (
                (self.disposition is RecoveryDisposition.VERIFIED_RESPONSE)
                != (self.verified_response is not None)
            )
            or (
                self.verified_response is not None
                and type(self.verified_response) is not VerifiedResponse
            )
        ):
            raise ValueError(
                "Choose one typed disposition and include evidence only for a verified reply."
            )
