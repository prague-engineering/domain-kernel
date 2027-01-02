"""Capture evidence and return an exact validated proposal draft."""

from __future__ import annotations

from abc import ABCMeta, abstractmethod
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from domain_kernel.discovery.application.commands.extract_captured_proposals_command import (
        ExtractCapturedProposalsCommand,
    )
    from domain_kernel.discovery.application.commands.extract_proposals_command import (
        ExtractProposalsCommand,
    )
    from domain_kernel.discovery.application.protocols.history_access import HistoryAccess
    from domain_kernel.discovery.application.value_objects.execution_key import ExecutionKey
    from domain_kernel.discovery.domain.snapshots.discovery_draft import DiscoveryDraft
    from domain_kernel.discovery.domain.value_objects.discovery_prompt import DiscoveryPrompt
    from domain_kernel.discovery.domain.value_objects.execution_profile import ExecutionProfile


class ExtractProposals(Protocol, metaclass=ABCMeta):
    """Capture evidence and return an exact validated proposal draft."""

    @abstractmethod
    def for_discovery(self) -> ExtractProposals:
        """Apply v23 limits only to the coordinated workflow, not standalone extraction."""
        ...

    @abstractmethod
    def require_guidance(self, *, prompt: DiscoveryPrompt) -> None:
        """Check storage permission before registering or resuming workflow input."""
        ...

    @abstractmethod
    def require_discovery(self, *, reinvocation: bool = False) -> None:
        """Check the selected reader declaration or structured gateway capability."""
        ...

    @property
    @abstractmethod
    def workflow_profile(self) -> str | None:
        """The execution profile of the configured staged gateway, when available."""
        ...

    @property
    @abstractmethod
    def history(self) -> HistoryAccess:
        """Supply the client's protected identity and observation capabilities."""
        ...

    @abstractmethod
    def execution_policy(self, *, key: ExecutionKey) -> ExecutionProfile:
        """Identify effective discovery settings after defaults and adapter limits."""
        ...

    @abstractmethod
    async def extract(self, *, command: ExtractProposalsCommand) -> DiscoveryDraft:
        """Return a validated result or a stored replay for the same requested extraction."""
        ...

    @abstractmethod
    async def extract_captured(self, *, command: ExtractCapturedProposalsCommand) -> DiscoveryDraft:
        """Recover or execute a request with its original schema, prompt and context."""
        ...
