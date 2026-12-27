"""Policy refusal before managed storage."""

from typing import ClassVar

from domain_kernel.shared.errors.coded_domain_error import CodedDomainError


class RetentionDeniedError(CodedDomainError):
    """An operation requires retention forbidden by the current policy."""

    _error_code: ClassVar[str] = "retention_denied"
