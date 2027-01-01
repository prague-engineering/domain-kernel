"""Discovery profiled discovery gateway."""

from __future__ import annotations

from abc import ABCMeta, abstractmethod
from typing import Protocol, runtime_checkable


@runtime_checkable
class ProfiledDiscoveryGateway(Protocol, metaclass=ABCMeta):
    """Expose versioned execution settings for a restartable discovery workflow."""

    @property
    @abstractmethod
    def discovery_profile(self) -> str | None:
        """Report the workflow's execution identity, when supplied.

        Keep the observed profile and effective configuration valid through
        entry into this discovery operation, including final capability and
        permission checks. Decline if this cannot be guaranteed. None denotes
        an absent profile and does not signal refusal.
        """
