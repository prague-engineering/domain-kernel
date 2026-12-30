"""Separate current access to stored guidance from permission to capture a new prompt."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from domain_kernel.data_handling import DataAccess, DataAction, DataCategory, granted
from domain_kernel.discovery.application.errors.dispatch_denied_error import DispatchDeniedError
from domain_kernel.shared.errors.retention_denied_error import RetentionDeniedError

if TYPE_CHECKING:
    from domain_kernel.data_handling import DataAuthority
    from domain_kernel.discovery.domain.identifiers.discovery_run_id import DiscoveryRunId
    from domain_kernel.discovery.domain.value_objects.discovery_prompt import DiscoveryPrompt


@dataclass(frozen=True, slots=True, kw_only=True)
class GuidanceAccess:
    """Check user-supplied instructions and questions, including gateway-free inspection."""

    actor: str
    authority: DataAuthority | None = field(repr=False)

    def may_process(self, reference: str) -> bool:
        """Check the same live processing grant on inspection and execution."""
        return granted(
            authority=self.authority,
            access=DataAccess(
                actor=self.actor,
                action=DataAction.PROCESS,
                category=DataCategory.MODEL_REQUEST,
                reference=reference,
            ),
        )

    def require_processing(self, reference: str) -> None:
        """Recheck permission outside the transaction at this host boundary."""
        if not self.may_process(reference):
            raise DispatchDeniedError(
                message="Obtain host processing permission for this operation."
            )

    @staticmethod
    def _custom(prompt: DiscoveryPrompt, /) -> bool:
        """Only caller-supplied guidance needs a separate grant."""
        return (
            prompt.additional_instructions is not None
            or prompt.prompt_override is not None
            or (
                prompt.schema_options is not None
                and bool(prompt.schema_options.competency_questions)
            )
        )

    def require_read(self, *, prompt: DiscoveryPrompt, run_id: DiscoveryRunId) -> None:
        """Check today's grant for the original run before exposing or reusing its prompt."""
        if self._custom(prompt) and not granted(
            authority=self.authority,
            access=DataAccess(
                actor=self.actor,
                action=DataAction.READ,
                category=DataCategory.DISCOVERY_GUIDANCE,
                reference=run_id.value,
            ),
        ):
            raise RetentionDeniedError(
                message="Obtain read permission for stored discovery_guidance."
            )

    def require_retention(self, *, prompt: DiscoveryPrompt, enabled: bool) -> None:
        """Check capture independently of the right to read a previous capture."""
        if not self._custom(prompt):
            return
        if not enabled or not granted(
            authority=self.authority,
            access=DataAccess(
                actor=self.actor,
                action=DataAction.RETAIN,
                category=DataCategory.DISCOVERY_GUIDANCE,
            ),
        ):
            raise RetentionDeniedError(
                message="Omit custom guidance and questions or authorize discovery_guidance."
            )
