from __future__ import annotations

from typing import TYPE_CHECKING, ClassVar

from domain_kernel.shared.errors.coded_domain_error import CodedDomainError

if TYPE_CHECKING:
    from domain_kernel.limits import LimitRecord


class ResourceLimitError(CodedDomainError):
    """The selected resource exceeds a configured processing limit."""

    _error_code: ClassVar[str] = "resource_limit"
    limit: LimitRecord | None
    observed: int | float | None

    def __init__(
        self,
        *,
        message: str = "Select a resource within the configured processing limit.",
        limit: LimitRecord | None = None,
        observed: float | None = None,
    ) -> None:
        """Describe recovery without exposing source details."""
        self.limit = limit
        self.observed = observed
        super().__init__(message=message if limit is None else f"{message} {limit.explanation}")
