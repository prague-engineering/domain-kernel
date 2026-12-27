"""Bind current client authority to SDK-managed adapters without global policy state."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, override

from domain_kernel.data_handling import DataAction, DataCategory
from domain_kernel.discovery.application.errors.dispatch_denied_error import DispatchDeniedError
from domain_kernel.discovery.application.protocols.batched_proposal_gateway import (
    BatchedProposalGateway,
)
from domain_kernel.discovery.application.protocols.binding_contract_gateway import (
    BindingContractGateway,
)
from domain_kernel.discovery.application.protocols.discovery_stage_limits import (
    DiscoveryStageLimits,
)
from domain_kernel.discovery.application.protocols.model_gateway import ModelGateway
from domain_kernel.discovery.application.protocols.profiled_discovery_gateway import (
    ProfiledDiscoveryGateway,
)
from domain_kernel.discovery.application.protocols.schema_discovery_gateway import (
    SchemaDiscoveryGateway,
)
from domain_kernel.discovery.domain.policies.schema_discovery_policy import SchemaDiscoveryPolicy
from domain_kernel.discovery.infrastructure.inference_access import InferenceAccess
from domain_kernel.discovery.infrastructure.replay.effect_guard import EffectGuard

if TYPE_CHECKING:
    from domain_kernel.discovery.application.requests.model_request import ModelRequest
    from domain_kernel.discovery.application.results.model_response import ModelResponse


@dataclass(frozen=True, kw_only=True)
class HostManagedGateway(ModelGateway):
    """Explicitly entrust generation and transport to host code outside SDK controls."""

    gateway: ModelGateway = field(repr=False)
    integration_id: str
    access: InferenceAccess = field(default_factory=InferenceAccess, repr=False)

    def __post_init__(self) -> None:
        """Require a nonempty identifier for this trust decision."""
        if type(self.integration_id) is not str or not self.integration_id.strip():
            raise ValueError("Identify the host integration")

    @property
    def batch_proposals(self) -> bool:
        """Preserve the host's supported batch persistence mode."""
        return isinstance(self.gateway, BatchedProposalGateway) and self.gateway.batch_proposals

    @property
    def discovery_stage_attempts(self) -> int:
        """Keep a tighter host stage allowance in force."""
        return (
            self.gateway.discovery_stage_attempts
            if isinstance(self.gateway, DiscoveryStageLimits)
            else SchemaDiscoveryPolicy.DISCOVERY_STAGE_ATTEMPTS
        )

    @property
    def binding_contract(self) -> str | None:
        """Preserve an explicitly selected relationship contract."""
        return (
            self.gateway.binding_contract
            if isinstance(self.gateway, BindingContractGateway)
            else None
        )

    @property
    def discovery_profile(self) -> str | None:
        """Keep workflow identity independent of host trust selection."""
        return (
            self.gateway.discovery_profile
            if isinstance(self.gateway, ProfiledDiscoveryGateway)
            else None
        )

    @property
    def supports_schema_discovery(self) -> bool:
        """Preserve the selected gateway's structured discovery capability."""
        return (
            isinstance(self.gateway, SchemaDiscoveryGateway)
            and self.gateway.supports_schema_discovery
        )

    @override
    async def generate(self, *, request: ModelRequest) -> ModelResponse:
        """Use only the explicitly selected host-owned transport."""
        if (
            self.access.policy.offline
            or self.access.policy.authorized_local_destinations
            or self.access.policy.authorized_remote_destinations
        ):
            raise DispatchDeniedError(
                message="Use a managed transport for offline or destination-restricted processing."
            )
        if not self.access.allows(
            action=DataAction.PROCESS,
            category=DataCategory.MODEL_REQUEST,
            reference=self.integration_id,
        ):
            raise DispatchDeniedError(
                message="Authorize the selected host processor before handoff."
            )
        async with EffectGuard.effect_guard(access=self.access, request=request):
            return await self.gateway.generate(request=request)
