"""Bind current client authority to SDK-managed adapters without global policy state."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from domain_kernel.configuration import InferencePolicy
from domain_kernel.data_handling import DataAccess, DataAction, DataCategory, granted
from domain_kernel.discovery.application.errors.dispatch_denied_error import DispatchDeniedError

if TYPE_CHECKING:
    from pathlib import Path

    from domain_kernel.configuration import InferenceDestination
    from domain_kernel.data_handling import DataAuthority


@dataclass(frozen=True, slots=True, kw_only=True)
class InferenceAccess:
    """The host sets ceilings at composition and may narrow them at each use."""

    policy: InferencePolicy = field(default_factory=InferencePolicy)
    authority: DataAuthority | None = field(default=None, repr=False)
    actor: str = "local"
    responses: bool = True
    requests: bool = False
    state_directory: Path | None = field(default=None, repr=False)

    def __post_init__(self) -> None:
        """Require literal permissions and validate even a copied route policy."""
        if type(self.requests) is not bool or type(self.responses) is not bool:
            raise TypeError("Supply explicit boolean journal permissions")
        object.__setattr__(self, "policy", InferencePolicy.model_validate(self.policy))

    def allows(
        self,
        *,
        action: DataAction,
        category: DataCategory,
        reference: str | None = None,
        destination: InferenceDestination | None = None,
        content: bytes | None = None,
    ) -> bool:
        """Fail closed on an invalid host decision."""
        return granted(
            authority=self.authority,
            access=DataAccess(
                action=action,
                category=category,
                actor=self.actor,
                reference=reference,
                destination=destination,
                content=content,
            ),
        )

    def may_capture(self, *, reference: str) -> bool:
        """Storage requires current permission irrespective of historical read access."""
        return self.responses and self.allows(
            action=DataAction.RETAIN, category=DataCategory.MODEL_RESPONSE, reference=reference
        )

    def check_target(self, *, destination: InferenceDestination) -> None:
        """Reject a hidden, insecure or unauthorized route before opening a connection."""
        policy = self.policy
        if destination.loopback:
            permitted = destination in policy.authorized_local_destinations and (
                destination.url.startswith("https:") or policy.allow_loopback_http
            )
        else:
            permitted = not policy.offline and destination in policy.authorized_remote_destinations
        if not permitted:
            raise DispatchDeniedError(
                message=(
                    "Authorize the exact deployment and secure endpoint in "
                    "InferencePolicy before sending."
                )
            )

    def authorize(self, *, destination: InferenceDestination, content: bytes) -> None:
        """The host sees every byte, including selected notices and reference fields."""
        self.check_target(destination=destination)
        if len(content) > self.policy.max_request_bytes:
            raise DispatchDeniedError(
                message="Reduce the encoded request to the configured byte limit."
            )
        if self.authority is None or not all(
            self.allows(
                action=action,
                category=DataCategory.MODEL_REQUEST,
                destination=destination,
                content=content,
            )
            for action in (DataAction.PROCESS, DataAction.TRANSMIT)
        ):
            raise DispatchDeniedError(
                message="Approve processing and transmission of this entire request."
            )
