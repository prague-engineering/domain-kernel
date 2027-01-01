"""Discovery schema discovery gateway."""

from __future__ import annotations

from abc import ABCMeta, abstractmethod
from typing import Protocol, runtime_checkable


@runtime_checkable
class SchemaDiscoveryGateway(Protocol, metaclass=ABCMeta):
    """Advertise support for the SDK's schema-model and schema-review requests."""

    @property
    @abstractmethod
    def supports_schema_discovery(self) -> bool:
        """Report support for versioned schema requests.

        For discovery, return True only if support and the effective
        configuration can hold through entry into this exact operation,
        including final checks. Otherwise return False.
        """
