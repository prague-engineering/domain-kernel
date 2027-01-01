"""Compose the selected gateway with private discovery receipt capabilities."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, override

from domain_kernel._gateway_binding import bind_gateway
from domain_kernel._history_replay import availability
from domain_kernel._journal_payloads import journals
from domain_kernel.discovery.application.errors.replay_unavailable_error import (
    ReplayUnavailableError,
)
from domain_kernel.discovery.application.protocols.history_access import HistoryAccess
from domain_kernel.discovery.infrastructure.host_managed_gateway import HostManagedGateway
from domain_kernel.discovery.infrastructure.langgraph.discovery_stage import DiscoveryStage
from domain_kernel.discovery.infrastructure.langgraph_gateway import LangGraphDiscoveryGateway
from domain_kernel.discovery.infrastructure.litellm_gateway import LiteLLMGateway
from domain_kernel.discovery.infrastructure.local_replay_gateway import LocalReplayGateway
from domain_kernel.discovery.infrastructure.managed_gateway import ManagedInferenceGateway
from domain_kernel.discovery.infrastructure.replay.journal_reply import JournalReply
from domain_kernel.discovery.infrastructure.replay.receipt_keys import ReceiptKeys
from domain_kernel.shared.errors.stale_state_error import StaleStateError

if TYPE_CHECKING:
    from domain_kernel.discovery.application.protocols.model_gateway import ModelGateway
    from domain_kernel.discovery.application.services.request_recorder import RequestRecorder
    from domain_kernel.discovery.application.value_objects.execution_key import ExecutionKey
    from domain_kernel.discovery.domain.value_objects.capture_reference import CaptureReference
    from domain_kernel.discovery.domain.value_objects.replay_availability import ReplayAvailability
    from domain_kernel.discovery.infrastructure.workspace_inference_access import (
        WorkspaceInferenceAccess,
    )
    from domain_kernel.shared.json_value import JsonValue


@dataclass(frozen=True, slots=True, kw_only=True)
class WorkspaceHistoryAccess(HistoryAccess):
    """Keep signing material in a separate private store, never in the execution ledger."""

    gateway: ModelGateway | None
    access: WorkspaceInferenceAccess

    @override
    async def key(self, *, version: str | None = None) -> ExecutionKey:
        return await asyncio.to_thread(
            ReceiptKeys.load,
            root=self.access.state_directory,
            create=version is None,
            version=version,
        )

    @override
    async def availability(
        self, *, version: str, captures: tuple[CaptureReference, ...]
    ) -> dict[str, ReplayAvailability]:
        if not captures:
            return {}
        try:
            key = await self.key(version=version)
        except (ReplayUnavailableError, StaleStateError):
            return {}
        return await asyncio.to_thread(
            availability,
            stores=journals(gateway=self.gateway),
            key=key,
            captures=captures,
        )

    @override
    async def discard_rejected(
        self, *, key: ExecutionKey, captures: tuple[CaptureReference, ...]
    ) -> None:
        stores = {
            key.fingerprint("journal", str(j.path.absolute())): j
            for j in journals(gateway=self.gateway)
        }
        for capture in captures:
            journal = stores.get(capture.journal)
            if journal is not None and capture.response is not None:
                await asyncio.to_thread(
                    journal.discard_rejected,
                    entry=capture.entry,
                    digest=JournalReply.binding(
                        key=key, entry=capture.entry, response=capture.response
                    ),
                )

    @override
    def bind(self, *, recorder: RequestRecorder) -> ModelGateway:
        if self.gateway is None:
            raise StaleStateError(message="No gateway is bound to this discovery run.")
        return bind_gateway(gateway=self.gateway, access=replace(self.access, recorder=recorder))

    @override
    def profile(self, *, stage: str | None = None) -> JsonValue:
        return self._describe(self.gateway, stage=stage)

    @override
    def routing(self) -> JsonValue:
        policy = self.access.policy
        return (
            policy.offline,
            policy.allow_loopback_http,
            tuple(
                sorted(
                    {(item.url, item.deployment) for item in policy.authorized_local_destinations}
                )
            ),
            tuple(
                sorted(
                    {(item.url, item.deployment) for item in policy.authorized_remote_destinations}
                )
            ),
        )

    @classmethod
    def _describe(cls, gateway: ModelGateway | None, *, stage: str | None) -> JsonValue:
        if type(gateway) is ManagedInferenceGateway:
            return ("managed", gateway.destination.url, gateway.destination.deployment)
        if type(gateway) is LiteLLMGateway:
            return (
                "litellm",
                gateway.api_base,
                gateway.model,
                gateway.max_output_tokens,
                gateway.reasoning_effort,
            )
        if type(gateway) is HostManagedGateway:
            return ("host", gateway.integration_id, gateway.discovery_profile)
        if type(gateway) is LocalReplayGateway:
            return (
                "journal",
                gateway.profile,
                gateway.max_attempts,
                cls._describe(gateway.gateway, stage=stage),
            )
        if type(gateway) is LangGraphDiscoveryGateway:
            return cls._staged(gateway=gateway, stage=stage)
        return None

    @classmethod
    def _staged(cls, *, gateway: LangGraphDiscoveryGateway, stage: str | None) -> JsonValue:
        if stage is not None:
            route = gateway.stage_routes.get(DiscoveryStage(stage))
            return (
                "stage",
                gateway.profile if route is None else route.profile,
                gateway.stage_timeout_seconds,
                gateway.max_request_bytes,
                cls._describe(gateway.gateway if route is None else route.gateway, stage=stage),
            )
        return (
            "staged",
            gateway.discovery_profile,
            gateway.profile,
            gateway.stage_timeout_seconds,
            gateway.max_request_bytes,
            cls._describe(gateway.gateway, stage=None),
            tuple(
                (name.value, route.profile, cls._describe(route.gateway, stage=None))
                for name, route in sorted(gateway.stage_routes.items())
            ),
        )
