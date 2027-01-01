"""Bind current client authority to SDK-managed adapters without global policy state."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, override

from domain_kernel.data_handling import DataAction, DataCategory
from domain_kernel.discovery.application.errors.dispatch_denied_error import DispatchDeniedError
from domain_kernel.discovery.application.errors.dispatch_uncertain_error import (
    DispatchUncertainError,
)
from domain_kernel.discovery.application.errors.inference_error import InferenceError
from domain_kernel.discovery.application.errors.inference_timeout_error import InferenceTimeoutError
from domain_kernel.discovery.application.errors.truncated_response_error import (
    TruncatedResponseError,
)
from domain_kernel.discovery.application.policies.attempt_policy import AttemptPolicy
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
from domain_kernel.discovery.application.results.model_response import ModelResponse
from domain_kernel.discovery.infrastructure.inference_access import InferenceAccess
from domain_kernel.discovery.infrastructure.replay.effect_guard import EffectGuard
from domain_kernel.discovery.infrastructure.workspace_inference_access import (
    WorkspaceInferenceAccess,
)

if TYPE_CHECKING:
    from domain_kernel.discovery.application.requests.model_request import ModelRequest


@dataclass(frozen=True, kw_only=True)
class HostManagedGateway(ModelGateway):
    """Explicitly entrust generation and transport to host code outside SDK controls.

    The host must keep discovery capability and effective configuration
    observations valid through entry into the wrapped gateway, including
    intervening checks, or decline the operation before entry. Binding this
    wrapper does not freeze the host's gateway.
    """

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
    def discovery_stage_attempts(self) -> int | None:
        """Keep a tighter host stage allowance in force."""
        return (
            self.gateway.discovery_stage_attempts
            if isinstance(self.gateway, DiscoveryStageLimits)
            else None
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

        def authorize() -> None:
            """Require live permission for the selected host processor."""
            if not self.access.allows(
                action=DataAction.PROCESS,
                category=DataCategory.MODEL_REQUEST,
                reference=self.integration_id,
            ):
                raise DispatchDeniedError(
                    message="Authorize the selected host processor before handoff."
                )

        authorize()
        async with EffectGuard.effect_guard(access=self.access, request=request) as frozen:
            if (
                not isinstance(self.access, WorkspaceInferenceAccess)
                or self.access.recorder is None
            ):
                authorize()
                # Standalone SDK expiry cancels this await. A host timeout originates inside it.
                try:
                    return await self.gateway.generate(request=frozen)
                except TimeoutError:
                    raise InferenceTimeoutError(timeout_seconds=None) from None
            recorder = self.access.recorder
            timeout = await recorder.release(authorize=authorize, process=authorize)
            try:
                response = await self._coordinated(request=replace(frozen, timeout_seconds=timeout))
            except TruncatedResponseError as error:
                if not AttemptPolicy.restricted_metadata(error.response):
                    raise
                await recorder.failed(error=error)
                raise InferenceError(message="Remove private host response metadata.") from None
            await recorder.received(response=response)
            if AttemptPolicy.restricted_metadata(response):
                raise InferenceError(message="Remove private host response metadata.")
            return response

    async def _coordinated(self, *, request: ModelRequest) -> ModelResponse:
        """Keep host exception details out of durable discovery failures and diagnostics."""
        try:
            response = await self.gateway.generate(request=request)
        except DispatchDeniedError as error:
            raise DispatchDeniedError(
                message="The selected host declined this request.",
                retryable=error.retryable,
            ) from None
        except (InferenceTimeoutError, TimeoutError):
            raise TimeoutError from None
        except TruncatedResponseError as error:
            raise TruncatedResponseError(response=error.response) from None
        except DispatchUncertainError:
            raise DispatchUncertainError(message="The host reported unresolved delivery.") from None
        except InferenceError as error:
            raise InferenceError(
                message="Inspect the selected host's response.",
                retryable=error.retryable,
            ) from None
        except Exception:  # noqa: BLE001 - Host messages may contain private request fields.
            raise DispatchUncertainError(
                message="Inspect delivery with the selected host before retrying."
            ) from None
        if type(response) is not ModelResponse:
            raise InferenceError(message="Return a typed host response.")
        return response
